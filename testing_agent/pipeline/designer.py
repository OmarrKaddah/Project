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
    if llm.provider_name == "mock":
        await ws_send({"type": "event", "event": "action", "message": "LLM is mock; using heuristic test plan."})
        return _heuristic_plan(page_model=page_model, existing_plan=existing_plan, feedback=feedback), {"tokens_in": 0, "tokens_out": 0}

    await ws_send({"type": "event", "event": "action", "message": f"Calling LLM provider: {llm.provider_name} ({llm.model_name})..."})

    schema_hint = {
        "url": "string",
        "cases": [
            {
                "id": "TC1",
                "name": "string",
                "description": "string",
                "steps": [
                    {"action": "goto", "url": "string"},
                    {
                        "action": "click|fill|assert_visible|assert_text_contains|assert_title_non_empty",
                        "locator": {"kind": "testid|css|text|label|role", "value": "..."},
                        "text": "optional",
                    },
                ],
            }
        ],
    }

    user_payload = {
        "task": "Design a high-coverage UI test plan for this page. Prefer stable locators (data-testid, id, role+name). Return ONLY valid JSON.",
        "feedback": feedback,
        "existing_plan": existing_plan,
        "page_model": {
            "url": page_model.get("url"),
            "title": page_model.get("title"),
            "elements": page_model.get("elements", [])[:120],
        },
        "required_schema": schema_hint,
    }

    messages = [
        {"role": "system", "content": "You are a QA automation assistant. Return ONLY valid JSON."},
        {"role": "user", "content": json.dumps(user_payload)},
    ]
    text, usage = await llm.chat(messages=messages, temperature=0.2)
    plan = _parse_plan_or_fallback(text=text, page_model=page_model, existing_plan=existing_plan, feedback=feedback)
    return plan, usage


def _parse_plan_or_fallback(
    *, text: str, page_model: Dict[str, Any], existing_plan: Optional[Dict[str, Any]], feedback: Optional[str]
) -> Dict[str, Any]:
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and isinstance(obj.get("cases"), list):
            obj.setdefault("url", page_model.get("url"))
            return obj
    except Exception:
        pass
    return _heuristic_plan(page_model=page_model, existing_plan=existing_plan, feedback=feedback)


def _heuristic_plan(
    *, page_model: Dict[str, Any], existing_plan: Optional[Dict[str, Any]], feedback: Optional[str]
) -> Dict[str, Any]:
    url = page_model.get("url") or (existing_plan or {}).get("url") or ""
    elements = page_model.get("elements") or []
    buttons = [e for e in elements if e.get("tag") == "button" or e.get("role") == "button"]
    inputs = [e for e in elements if e.get("tag") in {"input", "textarea", "select"} or e.get("role") in {"textbox", "combobox"}]

    cases = [
        {
            "id": "TC1",
            "name": "Page loads",
            "description": "Verify the page loads and has a non-empty title.",
            "steps": [{"action": "goto", "url": url}, {"action": "assert_title_non_empty"}],
        }
    ]

    if inputs and buttons:
        cases.append(
            {
                "id": "TC2",
                "name": "Basic interaction",
                "description": "Exercise one input and one primary action control (best-effort; update this plan for real business rules).",
                "steps": [
                    {"action": "goto", "url": url},
                    {"action": "fill", "locator": _best_locator_spec(inputs[0]), "text": "test"},
                    {"action": "click", "locator": _best_locator_spec(buttons[0])},
                ],
            }
        )

    if feedback:
        cases.append(
            {
                "id": "TC_feedback",
                "name": "User requested additions",
                "description": f"Manual placeholder based on feedback: {feedback[:180]}",
                "steps": [{"action": "goto", "url": url}],
            }
        )

    return {"url": url, "cases": cases}


def _best_locator_spec(element: Dict[str, Any]) -> Dict[str, Any]:
    best = element.get("best_locator") or {}
    kind = best.get("kind") or "css"
    value = best.get("value") or ""
    return {"kind": kind, "value": value}

