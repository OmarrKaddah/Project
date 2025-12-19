import json
import time
from typing import Any, Awaitable, Callable, Dict, List, Tuple

from testing_agent.browser import BrowserManager
from testing_agent.llm.client import LLMClient


JsonSend = Callable[[Dict[str, Any]], Awaitable[None]]


async def explore_page(*, ws_send: JsonSend, browser: BrowserManager, url: str, llm: LLMClient) -> Tuple[Dict[str, Any], Dict[str, int]]:
    page = await browser.start()
    await page.goto(url, wait_until="domcontentloaded")
    await page.wait_for_timeout(600)

    await ws_send({"type": "event", "event": "action", "message": "Extracting interactive elements from DOM..."})

    elements: List[Dict[str, Any]] = await page.evaluate(
        """
        () => {
          const pickText = (el) => {
            const t = (el.innerText || '').trim();
            if (t) return t.slice(0, 120);
            const v = (el.value || '').trim();
            if (v) return v.slice(0, 120);
            return '';
          };
          const els = Array.from(document.querySelectorAll(
            'a,button,input,select,textarea,[role=\"button\"],[role=\"link\"],[role=\"textbox\"],[role=\"combobox\"]'
          ));
          return els.slice(0, 250).map((el) => {
            const r = el.getBoundingClientRect();
            const form = el.closest('form');
            return {
              tag: el.tagName.toLowerCase(),
              type: el.getAttribute('type'),
              id: el.id || null,
              name: el.getAttribute('name'),
              testid: el.getAttribute('data-testid') || el.getAttribute('data-test') || el.getAttribute('data-qa') || null,
              placeholder: el.getAttribute('placeholder'),
              ariaLabel: el.getAttribute('aria-label'),
              role: el.getAttribute('role'),
              text: pickText(el),
              href: el.getAttribute('href'),
              classes: (el.className ? String(el.className).split(/\\s+/).filter(Boolean).slice(0, 6) : []),
              rect: { x: r.x, y: r.y, w: r.width, h: r.height },
              formId: form ? (form.id || form.getAttribute('name') || 'anonymous_form') : null
            };
          });
        }
        """
    )

    # Discover flows (forms and navigation)
    flows = await page.evaluate(
        """
        () => {
          const forms = Array.from(document.querySelectorAll('form'));
          const navs = Array.from(document.querySelectorAll('nav, [role=\"navigation\"]'));
          
          return {
            forms: forms.map((f, idx) => ({
              id: f.id || f.getAttribute('name') || `form_${idx}`,
              action: f.action || '',
              method: f.method || 'get',
              fieldCount: f.querySelectorAll('input, select, textarea').length
            })),
            navigation: navs.map((n, idx) => ({
              id: n.id || `nav_${idx}`,
              linkCount: n.querySelectorAll('a').length
            }))
          };
        }
        """
    )

    enriched_elements = [_enrich_element(e) for e in elements]
    
    # Build locator catalog
    locator_catalog = {
        "total_elements": len(enriched_elements),
        "by_reliability": {
            "high_confidence": [e for e in enriched_elements if (e.get("best_locator") or {}).get("score", 0) >= 85],
            "medium_confidence": [e for e in enriched_elements if 60 <= (e.get("best_locator") or {}).get("score", 0) < 85],
            "low_confidence": [e for e in enriched_elements if (e.get("best_locator") or {}).get("score", 0) < 60],
        },
        "by_type": {},
    }
    
    # Group by element type
    for elem in enriched_elements:
        elem_type = elem.get("tag", "unknown")
        if elem_type not in locator_catalog["by_type"]:
            locator_catalog["by_type"][elem_type] = []
        locator_catalog["by_type"][elem_type].append(elem)
    
    model = {
        "url": page.url,
        "title": await page.title(),
        "timestamp": time.time(),
        "elements": enriched_elements,
        "flows": flows,
        "locator_catalog": {
            "total_elements": locator_catalog["total_elements"],
            "high_confidence_count": len(locator_catalog["by_reliability"]["high_confidence"]),
            "medium_confidence_count": len(locator_catalog["by_reliability"]["medium_confidence"]),
            "low_confidence_count": len(locator_catalog["by_reliability"]["low_confidence"]),
            "element_types": {k: len(v) for k, v in locator_catalog["by_type"].items()},
        },
    }

    screenshot_path = browser.artifacts_dir / "explore_screenshot.png"
    await page.screenshot(path=str(screenshot_path), full_page=True)
    model["screenshot"] = str(screenshot_path)
    
    # Use LLM to analyze page and identify key areas for testing
    await ws_send({"type": "event", "event": "action", "message": f"Analyzing page structure with {llm.provider_name}..."})
    llm_insights = await _get_llm_insights(llm, model, ws_send)
    model["llm_insights"] = llm_insights
    
    # Extract usage from llm_insights
    usage_data = llm_insights.get("tokens_used", {})
    usage = {
        "tokens_in": usage_data.get("tokens_in", 0),
        "tokens_out": usage_data.get("tokens_out", 0),
    }
    
    return model, usage


async def _get_llm_insights(llm: LLMClient, page_model: Dict[str, Any], ws_send: JsonSend) -> Dict[str, Any]:
    """Use LLM to analyze the page and suggest testing priorities."""
    
    # Create a summary of the page for the LLM
    summary = {
        "url": page_model["url"],
        "title": page_model["title"],
        "total_elements": len(page_model["elements"]),
        "forms": page_model["flows"]["forms"],
        "navigation": page_model["flows"]["navigation"],
        "element_types": {k: len([e for e in page_model["elements"] if e["tag"] == k]) 
                         for k in set(e["tag"] for e in page_model["elements"])},
        "sample_elements": page_model["elements"][:50]  # First 50 elements
    }
    
    prompt = f"""Analyze this web page and provide testing insights.

PAGE SUMMARY:
{json.dumps(summary, indent=2)}

Provide insights as JSON:
{{
  "page_type": "e-commerce|blog|dashboard|landing|documentation|search|etc",
  "main_purpose": "brief description",
  "critical_flows": ["flow 1", "flow 2"],
  "priority_elements": ["describe 3-5 most important interactive elements"],
  "testing_suggestions": ["suggestion 1", "suggestion 2", "suggestion 3"]
}}

Return ONLY the JSON object:"""
    
    messages = [
        {"role": "system", "content": "You are a QA expert analyzing web pages. Return ONLY valid JSON."},
        {"role": "user", "content": prompt}
    ]
    
    text, usage = await llm.chat(messages=messages, temperature=0.3)
    
    # Try to extract JSON
    text = text.strip()
    if "```" in text:
        lines = text.split("\n")
        json_lines = []
        in_fence = False
        for line in lines:
            if line.strip().startswith("```"):
                if in_fence:
                    break
                in_fence = True
                continue
            if in_fence:
                json_lines.append(line)
        if json_lines:
            text = "\n".join(json_lines).strip()
    
    insights = json.loads(text)
    insights["tokens_used"] = usage
    return insights


def _enrich_element(e: Dict[str, Any]) -> Dict[str, Any]:
    e = dict(e)
    candidates = []
    if e.get("testid"):
        candidates.append({"kind": "testid", "value": e["testid"], "score": 100})
    if e.get("id"):
        candidates.append({"kind": "css", "value": f"#{e['id']}", "score": 95})
    if e.get("name") and e.get("tag") in {"input", "select", "textarea"}:
        candidates.append({"kind": "css", "value": f"{e['tag']}[name='{e['name']}']", "score": 80})
    if e.get("ariaLabel"):
        candidates.append({"kind": "label", "value": e["ariaLabel"], "score": 85})
    if e.get("role") and e.get("text"):
        candidates.append({"kind": "role", "value": {"role": e["role"], "name": e["text"]}, "score": 75})
    if e.get("text"):
        candidates.append({"kind": "text", "value": e["text"], "score": 60})
    if e.get("tag") and e.get("classes"):
        cls = "." + ".".join([c for c in e["classes"] if c and ":" not in c])
        if cls and cls != ".":
            candidates.append({"kind": "css", "value": f"{e['tag']}{cls}", "score": 35})

    candidates.sort(key=lambda c: c["score"], reverse=True)
    e["locator_candidates"] = candidates
    e["best_locator"] = candidates[0] if candidates else None
    return e
