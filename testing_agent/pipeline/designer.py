import json
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from testing_agent.llm.client import LLMClient


JsonSend = Callable[[Dict[str, Any]], Awaitable[None]]


async def design_tests(
    *,
    ws_send: JsonSend,
    llm: LLMClient,
    page_model: Dict[str, Any],
    existing_plan: Optional[Dict[str, Any]] = None,
    feedback: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, int]]:
    # Only Gemini is supported now
    await ws_send({"type": "event", "event": "action", "message": f"Calling LLM provider: {llm.provider_name} ({llm.model_name})..."})

    # Create a clearer prompt format
    prompt = f"""You are a QA automation engineer. Generate a test plan for the following web page.

PAGE INFORMATION:
- URL: {page_model.get("url")}
- Title: {page_model.get("title")}
- Interactive Elements: {len(page_model.get("elements", []))} found

TASK:
Create 5-8 essential test cases covering:
- Page load verification
- Critical input fields and forms
- Main buttons and clickable elements
- Key navigation links (top 3-5)
- Most important interactive widgets

Use stable locators from the elements below. Prefer: id (best), CSS selectors, text (if unique).

ELEMENTS (first 100):
{json.dumps(page_model.get("elements", [])[:100], indent=2)}

SUPPORTED ACTIONS ONLY:
- goto: Navigate to URL
- click: Click an element (requires "locator")
- fill: Fill input field (requires "locator" and "text")
- assert_title_non_empty: Check page has a title
- assert_visible: Check element is visible (requires "locator")
- assert_text_contains: Check element contains text (requires "locator" and "text")

DO NOT USE: assert_title, assert_element_visible, select_option, assert_url_contains, assert_title_equals

CRITICAL: Keep test cases concise. Max 5 steps per test. Use ONLY the 6 supported actions above.
Use specific locators - avoid text that matches multiple elements.

Required JSON format:
{{
  "url": "https://example.com",
  "cases": [
    {{
      "id": "TC1",
      "name": "Test name",
      "description": "Brief description",
      "steps": [
        {{"action": "goto", "url": "https://example.com"}},
        {{"action": "click", "locator": {{"kind": "css", "value": "#id"}}}},
        {{"action": "assert_title_non_empty"}}
      ]
    }}
  ]
}}

Return ONLY the JSON:"""

    messages = [
        {"role": "system", "content": "You are a JSON API. Return ONLY valid JSON. Be concise. Max 8 test cases. Use ONLY supported actions."},
        {"role": "user", "content": prompt},
    ]
    text, usage = await llm.chat(messages=messages, temperature=0.3)
    # Try to extract JSON from markdown fences if present
    text = _extract_json(text)
    plan = _parse_plan(text=text, page_model=page_model)
    # Add coverage analysis
    plan["coverage"] = _calculate_coverage(page_model, plan)
    return plan, usage


def _extract_json(text: str) -> str:
    """Extract JSON from markdown code fences if present, otherwise return as-is."""
    text = text.strip()
    
    # Try to extract from ```json ... ``` or ``` ... ```
    if "```" in text:
        lines = text.split("\n")
        in_fence = False
        json_lines = []
        
        for line in lines:
            if line.strip().startswith("```"):
                if in_fence:
                    break  # End of fence
                in_fence = True
                continue
            if in_fence:
                json_lines.append(line)
        
        if json_lines:
            return "\n".join(json_lines).strip()
    
    return text


def _parse_plan(*, text: str, page_model: Dict[str, Any]) -> Dict[str, Any]:
    """Parse LLM response into test plan. Raises error if invalid JSON."""
    # Clean control characters that can break JSON parsing
    import re
    # Remove control characters except newline, tab, carriage return
    text = re.sub(r'[\x00-\x08\x0B-\x0C\x0E-\x1F\x7F]', '', text)
    
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and isinstance(obj.get("cases"), list):
            obj.setdefault("url", page_model.get("url"))
            return obj
    except Exception as e:
        raise RuntimeError(f"LLM returned invalid JSON. Unable to parse test plan. Error: {str(e)}\n\nLLM Response:\n{text[:500]}") from e
    
    raise RuntimeError(f"LLM response is valid JSON but missing 'cases' array. Response: {text[:500]}")


def _best_locator_spec(element: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extract the best locator from an element, with safety checks."""
    best = element.get("best_locator")
    if not best:
        return None
    
    kind = best.get("kind")
    value = best.get("value")
    
    if not kind or value is None:
        return None
    
    return {"kind": kind, "value": value}


def _calculate_coverage(page_model: Dict[str, Any], test_plan: Dict[str, Any]) -> Dict[str, Any]:
    """Calculate which page elements are covered by the test plan."""
    elements = page_model.get("elements", [])
    cases = test_plan.get("cases", [])
    
    # Extract all locators used in test cases
    covered_locators = set()
    for case in cases:
        for step in case.get("steps", []):
            locator = step.get("locator")
            if locator:
                # Create a hashable representation of the locator
                kind = locator.get("kind", "")
                value = str(locator.get("value", ""))
                covered_locators.add(f"{kind}:{value}")
    
    # Categorize elements
    covered_elements = []
    uncovered_elements = []
    
    for elem in elements:
        elem_covered = False
        for candidate in elem.get("locator_candidates", []):
            kind = candidate.get("kind", "")
            value = str(candidate.get("value", ""))
            if f"{kind}:{value}" in covered_locators:
                elem_covered = True
                break
        
        if elem_covered:
            covered_elements.append({
                "tag": elem.get("tag"),
                "text": elem.get("text", "")[:50],
                "best_locator": elem.get("best_locator")
            })
        else:
            uncovered_elements.append({
                "tag": elem.get("tag"),
                "text": elem.get("text", "")[:50],
                "best_locator": elem.get("best_locator")
            })
    
    total = len(elements)
    covered_count = len(covered_elements)
    coverage_percentage = (covered_count / total * 100) if total > 0 else 0
    
    # Group uncovered by type for better visibility
    uncovered_by_type = {}
    for elem in uncovered_elements:
        elem_type = elem["tag"]
        if elem_type not in uncovered_by_type:
            uncovered_by_type[elem_type] = []
        uncovered_by_type[elem_type].append(elem)
    
    return {
        "total_elements": total,
        "covered_count": covered_count,
        "uncovered_count": len(uncovered_elements),
        "coverage_percentage": round(coverage_percentage, 1),
        "covered_elements": covered_elements[:20],  # Limit for JSON size
        "uncovered_by_type": {k: v[:10] for k, v in uncovered_by_type.items()},  # Top 10 per type
        "test_case_count": len(cases),
    }
    value = best.get("value") or ""
    return {"kind": kind, "value": value}

