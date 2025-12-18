import time
from typing import Any, Awaitable, Callable, Dict, List

from testing_agent.browser import BrowserManager


JsonSend = Callable[[Dict[str, Any]], Awaitable[None]]


async def explore_page(*, ws_send: JsonSend, browser: BrowserManager, url: str) -> Dict[str, Any]:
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
              rect: { x: r.x, y: r.y, w: r.width, h: r.height }
            };
          });
        }
        """
    )

    model = {
        "url": page.url,
        "title": await page.title(),
        "timestamp": time.time(),
        "elements": [_enrich_element(e) for e in elements],
    }

    screenshot_path = browser.artifacts_dir / "explore_screenshot.png"
    await page.screenshot(path=str(screenshot_path), full_page=True)
    model["screenshot"] = str(screenshot_path)
    return model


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
