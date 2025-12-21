from __future__ import annotations

import json
from collections import Counter
from typing import Any

from backend.llm.huggingface_router import HuggingFaceRouterClient, LLMJsonError, LLMUsage
from backend.models.page_model import PageModel
from backend.models.test_plan import CoverageSummary, TestCase, TestPlan, TestStep

"""
Phase 2: Collaborative Test Design.

This module turns a Phase 1 `PageModel` (ground truth elements + locator candidates)
into a Phase 2 `TestPlan` (a set of logical test cases and steps).

Implementation approach:
- Requires LLM (Hugging Face Router) to be configured and available
"""


def _preferred_locator(locators: dict[str, str]) -> str | None:
    """Choose the best available locator candidate (most stable first)."""
    if not locators:
        return None
    return (
        locators.get("testid")
        or locators.get("datatest")
        or locators.get("id")
        or locators.get("playwright_get_by_role")
        or locators.get("aria-label")
        or locators.get("name")
        or locators.get("css_path")
        or locators.get("xpath")
        or None
    )


def _coverage_from_cases(page_model: PageModel, cases: list[TestCase]) -> CoverageSummary:
    """
    Compute how many Phase 1 elements are referenced by the proposed test plan.

    This is the "coverage" visualization foundation used in Phase 2 UX.
    """
    element_ids = [e.element_id for e in page_model.elements]
    covered: set[str] = set()
    by_role = Counter()
    element_by_id = {e.element_id: e for e in page_model.elements}

    def add_covered(eid: str) -> None:
        covered.add(eid)
        role = (element_by_id.get(eid).role if element_by_id.get(eid) else None) or "unknown"
        by_role[role] += 1

    for case in cases:
        for eid in case.covered_element_ids:
            add_covered(eid)
        for step in case.steps:
            if step.element_id:
                add_covered(step.element_id)

    total = len(element_ids)
    covered_count = len([eid for eid in element_ids if eid in covered])
    pct = (covered_count / total * 100.0) if total else 0.0
    uncovered = [eid for eid in element_ids if eid not in covered]
    return CoverageSummary(
        total_elements=total,
        covered_elements=covered_count,
        coverage_pct=round(pct, 2),
        uncovered_element_ids=uncovered[:200],
        covered_by_role=dict(by_role),
    )


def _elements_for_llm(page_model: PageModel, limit: int = 120) -> list[dict[str, Any]]:
    """
    Reduce the page model into a compact payload for the LLM.

    We intentionally do not send the full DOM; only the pieces needed to propose tests.
    Includes enhanced context from exploration phase.
    """
    items = []
    for e in page_model.elements:
        element_data = {
            "element_id": e.element_id,
            "tag": e.tag,
            "role": e.role,
            "name": e.name,
            "text": e.text,
            "actions": e.actions,
            "preferred_locator": _preferred_locator(e.locators),
            "visible": e.visible,
            "enabled": e.enabled,
            "attributes": {
                k: v
                for k, v in (e.attributes or {}).items()
                if k in {"type", "placeholder", "href", "name", "id", "data-qa", "data-test"}
            },
        }
        
        # Add enhanced context from exploration phase
        if e.attributes:
            if "_duplicate_warning" in e.attributes:
                element_data["duplicate_warning"] = e.attributes["_duplicate_warning"]
            if "_test_guidance" in e.attributes:
                element_data["test_guidance"] = e.attributes["_test_guidance"]
            if "_form_context" in e.attributes:
                element_data["form_context"] = e.attributes["_form_context"]
            if "_opens_new_tab" in e.attributes:
                element_data["opens_new_tab"] = True
        
        items.append(element_data)
    return items[:limit]


def generate_test_plan(
    *,
    page_model: PageModel,
    feedback: str | None = None,
    llm: HuggingFaceRouterClient | None = None,
    current_plan: TestPlan | None = None,
) -> tuple[TestPlan, dict[str, Any]]:
    """
    Produce a Phase 2 test plan for a given explored page.
    
    The number of test cases is dynamic and determined by the LLM to maximize element coverage.

    Returns:
    - `TestPlan` (structured test cases and steps)
    - metadata dict (token usage, provider/model, and optional `llm_error`)
    
    Raises:
    - Exception if LLM is not configured or fails to generate a valid plan
    """
    llm = llm or HuggingFaceRouterClient()

    if not llm.is_configured():
        raise RuntimeError(
            "LLM is not configured. Test plan generation requires a configured LLM provider."
        )

    plan, usage = _generate_with_llm(
        llm=llm,
        page_model=page_model,
        feedback=feedback,
        current_plan=current_plan,
    )
    plan = _sanitize_plan(plan, page_model)
    plan.coverage = _coverage_from_cases(page_model, plan.cases)
    return plan, {
        "tokens_used": usage.total_tokens,
        "provider": "huggingface_router",
        "model": llm.model,
    }


def _generate_with_llm(
    *,
    llm: HuggingFaceRouterClient,
    page_model: PageModel,
    feedback: str | None,
    current_plan: TestPlan | None,
) -> tuple[TestPlan, LLMUsage]:
    """
    Ask the LLM to produce a test plan JSON object and validate it with Pydantic.

    We do a single retry using a "JSON repair" prompt if the first response isn't valid JSON.
    """
    system = (
        "You are a senior QA engineer. Your task is to propose a high-coverage test plan for a single web page.\n"
        "Return ONLY valid JSON (no markdown). Use double quotes and valid JSON types.\n"
        "The JSON must match the provided schema. Do not invent elements.\n"
        "Use the provided element_id values when referencing elements.\n"
        "Keep the plan practical for Playwright + Python.\n"
        "Be concise: avoid null fields, keep steps short, and limit each test to ~3-6 steps.\n"
        "\n"
        "ITERATIVE DESIGN:\n"
        "- If 'current_plan' exists, it's the BASELINE - modify it according to user feedback\n"
        "- Interpret feedback naturally: 'add' means append, 'remove' means delete, 'fix/change/update' means modify\n"
        "- ALWAYS return the COMPLETE plan (all test cases) - even if feedback only affects one test\n"
        "- If feedback is vague or empty, improve coverage by adding relevant tests\n"
        "- If no current_plan exists, generate a comprehensive test plan from scratch\n"
        "\n"
        "IMPORTANT GUIDANCE FROM EXPLORATION:\n"
        "- Pay attention to 'duplicate_warning' - use data-qa/data-test attributes or form_context to disambiguate\n"
        "- Follow 'test_guidance' provided for each element - it contains crucial disambiguation strategies\n"
        "- For elements with 'opens_new_tab=true', do NOT use expect_page context manager\n"
        "- Use exact URL patterns (e.g., 'https://example.com/login' not '/login') for assertions\n"
        "- When multiple elements share the same name, filter by form_context or use specific data attributes"
    )

    schema = {
        "cases": [
            {
                "id": "tc_001",
                "title": "string",
                "description?": "string",
                "priority?": 1,
                "enabled?": True,
                "tags?": ["smoke"],
                "covered_element_ids?": ["el_0001"],
                "steps": [
                    {
                        "action": "click|type|select|assert_visible|assert_enabled|assert_text|assert_url_contains",
                        "element_id?": "el_0001",
                        "locator_hint?": "string",
                        "value?": "string",
                        "assertion?": "string",
                        "note?": "string",
                    }
                ],
            }
        ],
    }

    elements = _elements_for_llm(page_model, limit=140)
    
    # Put context in system prompt for better understanding
    current_plan_context = (f"Current Test Plan: {len(current_plan.cases)} existing test cases\n" if current_plan else "No existing test plan - create from scratch\n")
    
    system = (
        "You are a senior QA engineer. Your task is to propose a high-coverage test plan for a single web page.\n"
        "\n"
        "CRITICAL - OUTPUT FORMAT:\n"
        "- Return ONLY a valid JSON object (no markdown, no code blocks, no explanation)\n"
        "- Use double quotes for strings, no trailing commas\n"
        "- The JSON must exactly match the provided schema\n"
        "- Start your response with { and end with }\n"
        "\n"
        "REQUIREMENTS:\n"
        "- Do not invent elements - only use provided element_id values\n"
        "- Use the provided element_id values when referencing elements.\n"
        "- Keep the plan practical for Playwright + Python.\n"
        "- Be concise: avoid null fields, keep steps short, and limit each test to ~3-6 steps.\n"
        "\n"
        "CRITICAL - ITERATIVE DESIGN RULES:\n"
        "1. If 'current_plan' exists with test cases, you MUST include ALL of them in your response\n"
        "2. When user says 'add X': Keep ALL existing tests + add new ones\n"
        "3. When user says 'remove X': Keep ALL other tests, only remove the specified one\n"
        "4. When user says 'modify/fix/change X': Keep ALL tests, only modify the specified one\n"
        "5. NEVER return an empty 'cases' array if current_plan has tests - always return the full plan\n"
        "6. If no current_plan exists, generate a comprehensive plan from scratch\n"
        "\n"
        "IMPORTANT GUIDANCE FROM EXPLORATION:\n"
        "- Pay attention to 'duplicate_warning' - use data-qa/data-test attributes or form_context to disambiguate\n"
        "- Follow 'test_guidance' provided for each element - it contains crucial disambiguation strategies\n"
        "- For elements with 'opens_new_tab=true', do NOT use expect_page context manager\n"
        "- Use exact URL patterns (e.g., 'https://example.com/login' not '/login') for assertions\n"
        "- When multiple elements share the same name, filter by form_context or use specific data attributes\n"
        "\n"
        "CONTEXT FOR THIS PAGE:\n"
        f"Page URL: {page_model.url}\n"
        f"Page Title: {page_model.title}\n"
        f"Available Elements: {len(elements)} elements provided below\n"
        f"{current_plan_context}"
    )
    
    instructions = [
        "Prefer stable locators (data-testid > data-qa > id > role+name > name > css_path > xpath).",
        "For DUPLICATE elements, check 'duplicate_warning' and 'test_guidance' fields for disambiguation strategies.",
        "Use data-qa or data-test attributes when provided to ensure unique element selection.",
        "Consider form_context when dealing with forms - use it to scope locators (e.g., filter by form text).",
        "For links that open new tabs (opens_new_tab=true), just click them - don't use expect_page().",
        "Use FULL URLs in assertions (e.g., 'https://example.com/page' not '/page').",
        "Include at least: a smoke test, a navigation/link test if links exist, a form/input test if inputs exist.",
        "Try to cover a variety of roles (button/link/textbox/checkbox/select).",
        "Each test case should list covered_element_ids and include steps.",
        "Omit optional fields if you would otherwise set them to null.",
        "Create as many test cases as necessary to maximize element coverage.",
        "Aim to cover ALL provided elements with comprehensive test scenarios.",
    ]
    
    # User message is now simple and direct
    user_message = feedback or "Generate a comprehensive test plan to maximize element coverage."
    
    user = {
        "user_request": user_message,
        "elements": elements,
        "current_plan": (current_plan.model_dump() if current_plan else None),
        "instructions": instructions,
        "schema": schema,
    }

    user_json = json.dumps(user, ensure_ascii=False, separators=(",", ":"))

    usage_total = LLMUsage()
    try:
        obj, usage = llm.chat_json(
            system=system, user=user_json, temperature=0.2, max_tokens=4000
        )
        usage_total = LLMUsage(
            prompt_tokens=usage_total.prompt_tokens + usage.prompt_tokens,
            completion_tokens=usage_total.completion_tokens + usage.completion_tokens,
            total_tokens=usage_total.total_tokens + usage.total_tokens,
        )
    except LLMJsonError as e:
        # One retry: ask the model to repair its own output into strict JSON.
        repair_system = (
            "You are a strict JSON repair tool. Convert the provided text into VALID JSON ONLY.\n"
            "Return ONLY the corrected JSON object and nothing else."
        )
        repair_user = json.dumps(
            {"invalid_output": e.raw_text, "schema": schema}, ensure_ascii=False
        )
        obj, usage = llm.chat_json(
            system=repair_system, user=repair_user, temperature=0.0, max_tokens=4000
        )
        usage_total = LLMUsage(
            prompt_tokens=usage_total.prompt_tokens + usage.prompt_tokens,
            completion_tokens=usage_total.completion_tokens + usage.completion_tokens,
            total_tokens=usage_total.total_tokens + usage.total_tokens,
        )

    plan = TestPlan.model_validate(obj)

    # Ensure URL/title are always present
    plan.url = plan.url or page_model.url
    plan.title = plan.title or page_model.title

    # SAFETY NET: If we had a current_plan and LLM returned fewer tests, merge them
    if current_plan and len(current_plan.cases) > 0 and len(plan.cases) < len(current_plan.cases):
        # Check if this looks like an "add" request
        if feedback and any(word in feedback.lower() for word in ['add', 'include', 'create', 'new', 'more']):
            # LLM probably only returned the new tests - merge with existing
            existing_ids = {c.id for c in current_plan.cases}
            new_tests = [c for c in plan.cases if c.id not in existing_ids]
            # Keep all existing tests + add new ones
            plan.cases = current_plan.cases + new_tests
        elif not feedback or feedback.strip() == "":
            # Empty feedback but fewer tests - something went wrong, keep existing
            plan.cases = current_plan.cases

    return plan, usage_total


def _sanitize_plan(plan: TestPlan, page_model: PageModel) -> TestPlan:
    """
    Ensure the plan doesn't reference element IDs that do not exist in the page model.

    This guards against hallucinated IDs and keeps Phase 3/4 reliable.
    """
    valid_ids = {e.element_id for e in page_model.elements}
    sanitized_cases: list[TestCase] = []
    for case in plan.cases:
        case.covered_element_ids = [eid for eid in case.covered_element_ids if eid in valid_ids]
        sanitized_steps: list[TestStep] = []
        for step in case.steps:
            if step.element_id is None or step.element_id in valid_ids:
                sanitized_steps.append(step)
        case.steps = sanitized_steps
        sanitized_cases.append(case)
    plan.cases = sanitized_cases
    return plan


