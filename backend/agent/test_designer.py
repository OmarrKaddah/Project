from __future__ import annotations

import json
from collections import Counter
from typing import Any

from backend.llm.huggingface_router import HuggingFaceRouterClient, LLMJsonError, LLMUsage
from backend.models.page_model import PageElement, PageModel
from backend.models.test_plan import CoverageSummary, TestCase, TestPlan, TestStep

"""
Phase 2: Collaborative Test Design.

This module turns a Phase 1 `PageModel` (ground truth elements + locator candidates)
into a Phase 2 `TestPlan` (a set of logical test cases and steps).

Implementation approach:
- Prefer using an LLM (Hugging Face Router) when configured
- Fall back to deterministic heuristics when the LLM is unavailable or produces invalid output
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
    """
    items = []
    for e in page_model.elements:
        items.append(
            {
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
                    if k in {"type", "placeholder", "href", "name", "id"}
                },
            }
        )
    return items[:limit]


def generate_test_plan(
    *,
    page_model: PageModel,
    feedback: str | None = None,
    max_cases: int = 8,
    llm: HuggingFaceRouterClient | None = None,
    current_plan: TestPlan | None = None,
) -> tuple[TestPlan, dict[str, Any]]:
    """
    Produce a Phase 2 test plan for a given explored page.

    Returns:
    - `TestPlan` (structured test cases and steps)
    - metadata dict (token usage, provider/model, and optional `llm_error`)
    """
    llm = llm or HuggingFaceRouterClient()

    if llm.is_configured():
        try:
            plan, usage = _generate_with_llm(
                llm=llm,
                page_model=page_model,
                feedback=feedback,
                max_cases=max_cases,
                current_plan=current_plan,
            )
            plan = _sanitize_plan(plan, page_model)
            plan.coverage = _coverage_from_cases(page_model, plan.cases)
            return plan, {
                "tokens_used": usage.total_tokens,
                "provider": "huggingface_router",
                "model": llm.model,
            }
        except Exception as e:
            llm_error = str(e)
            if isinstance(e, LLMJsonError):
                preview = (e.raw_text or "").strip().replace("\r", "")
                if len(preview) > 800:
                    preview = preview[:800] + "…"
                llm_error = f"{llm_error}\n\nRaw output preview:\n{preview}"
            plan = _generate_heuristic(page_model=page_model, max_cases=max_cases)
            plan.coverage = _coverage_from_cases(page_model, plan.cases)
            return plan, {
                "tokens_used": 0,
                "provider": "heuristic_fallback",
                "model": llm.model,
                "llm_error": llm_error,
            }

    plan = _generate_heuristic(page_model=page_model, max_cases=max_cases)
    plan.coverage = _coverage_from_cases(page_model, plan.cases)
    return plan, {"tokens_used": 0, "provider": "heuristic", "model": None}


def _generate_with_llm(
    *,
    llm: HuggingFaceRouterClient,
    page_model: PageModel,
    feedback: str | None,
    max_cases: int,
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
        "Be concise: avoid null fields, keep steps short, and limit each test to ~3-6 steps."
    )

    schema = {
        "url": "string",
        "title": "string",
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
    user = {
        "page": {"url": page_model.url, "title": page_model.title},
        "max_cases": max_cases,
        "elements": elements,
        "current_plan": (current_plan.model_dump() if current_plan else None),
        "feedback": feedback or "",
        "instructions": [
            "Prefer stable locators (data-testid > id > role+name > name > css_path > xpath).",
            "Include at least: a smoke test, a navigation/link test if links exist, a form/input test if inputs exist.",
            "Try to cover a variety of roles (button/link/textbox/checkbox/select).",
            "Each test case should list covered_element_ids and include steps.",
            "Omit optional fields if you would otherwise set them to null.",
        ],
        "schema": schema,
    }

    user_json = json.dumps(user, ensure_ascii=False, separators=(",", ":"))

    usage_total = LLMUsage()
    try:
        obj, usage = llm.chat_json(
            system=system, user=user_json, temperature=0.2, max_tokens=2200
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
            system=repair_system, user=repair_user, temperature=0.0, max_tokens=2200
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
    plan.cases = plan.cases[: max(1, max_cases)]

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


def _pick(elements: list[PageElement], *, role: str | None = None, tag: str | None = None) -> PageElement | None:
    """Pick the first element matching a role or tag (used by heuristic planner)."""
    for e in elements:
        if role and e.role == role:
            return e
        if tag and e.tag == tag:
            return e
    return None


def _step(action: str, el: PageElement | None, *, value: str | None = None, assertion: str | None = None, note: str | None = None) -> TestStep:
    """Create a single test step referencing an element (if provided)."""
    return TestStep(
        action=action,
        element_id=(el.element_id if el else None),
        locator_hint=(_preferred_locator(el.locators) if el else None),
        value=value,
        assertion=assertion,
        note=note,
    )


def _generate_heuristic(*, page_model: PageModel, max_cases: int) -> TestPlan:
    """
    Deterministic fallback plan generator.

    It attempts to cover a few common UX primitives:
    - smoke visibility
    - link clicking
    - typing in a textbox
    - toggling checkbox/radio
    - selecting a dropdown option
    """
    elements = page_model.elements
    button = _pick(elements, role="button") or _pick(elements, tag="button")
    link = _pick(elements, role="link") or _pick(elements, tag="a")
    textbox = _pick(elements, role="textbox") or _pick(elements, tag="input")
    checkbox = _pick(elements, role="checkbox")
    select = _pick(elements, tag="select")

    cases: list[TestCase] = []

    smoke_steps = [
        _step(
            "assert_visible",
            button or link or textbox,
            note="Representative control should be visible",
        ),
    ]
    cases.append(
        TestCase(
            id="tc_001",
            title="Smoke: page renders and key control visible",
            description="Basic smoke validation to ensure the page is interactive.",
            priority=1,
            tags=["smoke"],
            covered_element_ids=[e.element_id for e in [button, link, textbox] if e],
            steps=smoke_steps,
        )
    )

    if link:
        cases.append(
            TestCase(
                id="tc_002",
                title="Navigation: link is clickable",
                description="Validate a primary link can be clicked (navigation if applicable).",
                priority=2,
                tags=["navigation"],
                covered_element_ids=[link.element_id],
                steps=[_step("click", link)],
            )
        )

    if textbox:
        cases.append(
            TestCase(
                id="tc_003",
                title="Form: input accepts typing",
                description="Validate typing into a textbox works.",
                priority=2,
                tags=["form"],
                covered_element_ids=[textbox.element_id],
                steps=[_step("type", textbox, value="test value")],
            )
        )

    if checkbox:
        cases.append(
            TestCase(
                id="tc_004",
                title="Control: checkbox can be toggled",
                description="Validate checkbox can be clicked/toggled.",
                priority=3,
                tags=["control"],
                covered_element_ids=[checkbox.element_id],
                steps=[_step("click", checkbox)],
            )
        )

    if select:
        cases.append(
            TestCase(
                id="tc_005",
                title="Control: select dropdown can be used",
                description="Validate a select control can be changed.",
                priority=3,
                tags=["control"],
                covered_element_ids=[select.element_id],
                steps=[_step("select", select, value="(choose an option)")],
            )
        )

    return TestPlan(url=page_model.url, title=page_model.title, cases=cases[:max_cases])
