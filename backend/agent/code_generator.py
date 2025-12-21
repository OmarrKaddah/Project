from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from backend.llm.huggingface_router import HuggingFaceRouterClient, LLMJsonError
from backend.models.code_artifact import CodeArtifact, ImplementationResult
from backend.models.page_model import PageModel
from backend.models.test_plan import TestCase, TestPlan, TestStep

LOCATOR_PRIORITY: tuple[str, ...] = (
    "testid",
    "datatest",    "data-qa",    "id",
    "playwright_get_by_role",
    "aria-label",
    "name",
    "css_path",
    "xpath",
    "playwright_get_by_text",
)


@dataclass(frozen=True)
class CodeGenMeta:
    """Metadata about how code was produced (LLM vs template fallback)."""

    provider: str
    model: str | None
    tokens_used: int
    llm_error: str | None = None


def generate_playwright_code(
    *,
    page_model: PageModel,
    test_plan: TestPlan,
    case_ids: list[str] | None = None,
    headless: bool = False,
    base_url: str | None = None,
    use_llm: bool = True,
    llm: HuggingFaceRouterClient | None = None,
) -> tuple[ImplementationResult, CodeGenMeta]:
    """
    Phase 3: Implementation (code generation).

    Given:
    - a Phase 1 `PageModel` (elements + locator hints)
    - a Phase 2 `TestPlan` (logical test cases + steps)

    Produce an `ImplementationResult` containing runnable pytest+Playwright files.
    """
    llm = llm or HuggingFaceRouterClient()
    selected_cases = _select_cases(test_plan, case_ids)

    if use_llm and llm.is_configured():
        try:
            result, meta = _generate_with_llm(
                llm=llm,
                page_model=page_model,
                cases=selected_cases,
                headless=headless,
                base_url=base_url,
            )
            return result, meta
        except Exception as e:
            fallback = _generate_template(
                page_model=page_model,
                cases=selected_cases,
                headless=headless,
                base_url=base_url,
            )
            err = str(e)
            if isinstance(e, LLMJsonError):
                preview = (e.raw_text or "").strip().replace("\r", "")
                if len(preview) > 800:
                    preview = preview[:800] + "…"
                err = f"{err}\n\nRaw output preview:\n{preview}"
            return fallback, CodeGenMeta(
                provider="template_fallback",
                model=llm.model,
                tokens_used=0,
                llm_error=err,
            )

    result = _generate_template(
        page_model=page_model,
        cases=selected_cases,
        headless=headless,
        base_url=base_url,
    )
    return result, CodeGenMeta(provider="template", model=None, tokens_used=0)


def _select_cases(plan: TestPlan, case_ids: list[str] | None) -> list[TestCase]:
    """Select enabled test cases, optionally filtered by explicit IDs."""
    if not plan.cases:
        return []
    if not case_ids:
        return [c for c in plan.cases if c.enabled]
    wanted = set(case_ids)
    return [c for c in plan.cases if c.id in wanted and c.enabled]


def _preferred_locator(locators: dict[str, str]) -> tuple[str, str] | None:
    """Pick the best locator candidate according to `LOCATOR_PRIORITY`."""
    if not locators:
        return None
    for key in LOCATOR_PRIORITY:
        val = locators.get(key)
        if val:
            return key, val
    return None


_GET_BY_ROLE_RE = re.compile(
    r"""page\.get_by_role\(\s*(?P<role>["'][^"']+["'])\s*,\s*name\s*=\s*(?P<name>["'][^"']+["'])\s*\)"""
)
_GET_BY_TEXT_RE = re.compile(r"""page\.get_by_text\(\s*(?P<txt>["'][^"']+["'])\s*\)""")


def _locator_expr_for_element(element: dict[str, Any]) -> str:
    """
    Convert an element's best locator candidate into a Playwright locator expression.

    This returns a string like:
    - `page.locator("#submit")`
    - `page.get_by_role("button", name="Save")`
    """
    locators: dict[str, str] = element.get("locators") or {}
    picked = _preferred_locator(locators)
    if not picked:
        return "page.locator('body')"
    key, val = picked

    if key == "xpath":
        return f"page.locator({json.dumps('xpath=' + val)})"
    if key in ("testid", "datatest", "data-qa", "id", "aria-label", "name", "css_path", "href"):
        return f"page.locator({json.dumps(val)})"
    if key == "playwright_get_by_role":
        m = _GET_BY_ROLE_RE.match(val.strip())
        if m:
            return f"page.get_by_role({m.group('role')}, name={m.group('name')})"
        return "page.locator('body')"
    if key == "playwright_get_by_text":
        m = _GET_BY_TEXT_RE.match(val.strip())
        if m:
            return f"page.get_by_text({m.group('txt')})"
        return "page.locator('body')"
    return "page.locator('body')"


def _generate_template(
    *,
    page_model: PageModel,
    cases: list[TestCase],
    headless: bool,
    base_url: str | None,
) -> ImplementationResult:
    """
    Deterministic code generator used when:
    - the LLM is disabled/unavailable, or
    - the LLM output fails validation/parsing.

    This produces a small, consistent test suite that should be easy to read and modify.
    """
    element_by_id = {e.element_id: e.model_dump() for e in page_model.elements}
    url = base_url or page_model.url

    test_lines: list[str] = [
        "import re",
        "from playwright.sync_api import expect",
        "",
        "def goto(page):",
        f"    page.goto({json.dumps(url)}, wait_until='domcontentloaded')",
        "    page.wait_for_load_state('networkidle')",
        "",
    ]

    notes: list[str] = []
    if not cases:
        notes.append("No enabled test cases were selected; file contains only boilerplate.")

    for tc in cases:
        func_name = _safe_py_ident(tc.id)
        title = (tc.title or tc.id).replace('"', '\\"')
        test_lines.append(f"def test_{func_name}(page):")
        test_lines.append(f'    """{title}"""')
        test_lines.append("    goto(page)")
        for step in (tc.steps or []):
            test_lines.extend(_render_step(step, element_by_id))
        test_lines.append("")

    conftest_lines = [
        "import pytest",
        "from playwright.sync_api import sync_playwright",
        "",
        "@pytest.fixture()",
        "def page():",
        "    with sync_playwright() as p:",
        f"        browser = p.chromium.launch(headless={headless})",
        "        context = browser.new_context()",
        "        page = context.new_page()",
        "        yield page",
        "        context.close()",
        "        browser.close()",
        "",
    ]

    readme_lines = [
        "# Generated Playwright tests (Phase 3)",
        "",
        "## Run",
        "```bash",
        "pip install -r requirements.txt",
        "playwright install",
        "pytest -q",
        "```",
        "",
        "## Notes",
    ] + [f"- {n}" for n in (notes or ["Locator quality depends on Phase 1 extraction."])]

    artifacts = [
        CodeArtifact(filename="tests/conftest.py", content="\n".join(conftest_lines)),
        CodeArtifact(
            filename="tests/test_generated.py",
            content="\n".join(test_lines).rstrip() + "\n",
        ),
        CodeArtifact(
            filename="tests/README.md",
            content="\n".join(readme_lines) + "\n",
            language="markdown",
        ),
    ]

    return ImplementationResult(artifacts=artifacts, entrypoint="pytest -q", notes=notes)


def _render_step(step: TestStep, element_by_id: dict[str, dict[str, Any]]) -> list[str]:
    """
    Render a single Phase 2 step into one-or-more Python code lines.

    Unknown actions are preserved as a comment so the user can adjust manually.
    """
    action = (step.action or "").strip()
    eid = step.element_id
    el = element_by_id.get(eid) if eid else None
    locator_expr = _locator_expr_for_element(el) if el else None

    lines: list[str] = []
    if action == "assert_url_contains":
        frag = step.value or step.assertion or ""
        if frag:
            lines.append(f"    assert {json.dumps(frag)} in page.url")
        return lines

    if not locator_expr:
        lines.append(f"    # Skipped step (no element): {action}")
        return lines

    if action == "click":
        lines.append(f"    {locator_expr}.click()")
    elif action == "type":
        val = step.value or "test value"
        lines.append(f"    {locator_expr}.fill({json.dumps(val)})")
    elif action == "select":
        val = step.value or ""
        if val:
            lines.append(f"    {locator_expr}.select_option({json.dumps(val)})")
        else:
            lines.append(f"    # TODO: choose an option for {eid}")
    elif action == "assert_visible":
        lines.append(f"    expect({locator_expr}).to_be_visible()")
    elif action == "assert_enabled":
        lines.append(f"    expect({locator_expr}).to_be_enabled()")
    elif action == "assert_text":
        expected = step.assertion or step.value or ""
        if expected:
            lines.append(f"    expect({locator_expr}).to_contain_text({json.dumps(expected)})")
        else:
            lines.append(f"    # TODO: add expected text for {eid}")
    else:
        lines.append(f"    # Unknown action: {json.dumps(action)}")
    return lines


def _safe_py_ident(s: str) -> str:
    """Turn a string into a safe python identifier fragment (for function names)."""
    s = re.sub(r"[^0-9a-zA-Z_]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        return "case"
    if s[0].isdigit():
        return f"case_{s}"
    return s.lower()


def _generate_with_llm(
    *,
    llm: HuggingFaceRouterClient,
    page_model: PageModel,
    cases: list[TestCase],
    headless: bool,
    base_url: str | None,
) -> tuple[ImplementationResult, CodeGenMeta]:
    """
    Ask the LLM to generate a full runnable test suite.

    We still validate the output with Pydantic and enforce a minimum requirement:
    a `tests/conftest.py` providing a `page` fixture must exist.
    """
    system = (
        "You generate clean Playwright+Python test code.\n"
        "Return ONLY valid JSON (no markdown) with keys: artifacts (list), entrypoint (string), notes (list).\n"
        "Each artifact: {filename, content, language}. Keep filenames under tests/.\n"
        "Use pytest style. Do not hallucinate elements; use element_id references and locator hints.\n"
        "IMPORTANT: When elements have _duplicate_warning, prefer data-qa attributes or use form context for disambiguation. "
        "Follow any _test_guidance instructions. If _form_context is present, consider using filter(has_text=...) or locator('form') chains. "
        "Prioritize locators in this order: testid, datatest, data-qa, id, then role-based.\n"
        "Keep code runnable and minimal."
    )

    # Include all element attributes, especially enhanced context from exploration phase
    elements = {e.element_id: e.model_dump() for e in page_model.elements}
    payload = {
        "page": {"url": base_url or page_model.url, "title": page_model.title},
        "headless": headless,
        "cases": [c.model_dump() for c in cases],
        "elements": elements,
        "notes": "Elements may have _duplicate_warning, _test_guidance, _form_context, and _opens_new_tab attributes to help with disambiguation.",
    }
    user = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    obj, usage = llm.chat_json(system=system, user=user, temperature=0.05, max_tokens=2600)
    result = ImplementationResult.model_validate(obj)

    result.artifacts = [
        a for a in result.artifacts if a.filename.replace("\\", "/").startswith("tests/")
    ]
    if not _has_conftest(result.artifacts):
        result.artifacts.append(
            CodeArtifact(filename="tests/conftest.py", content=_default_conftest(headless=headless))
        )
    if not result.entrypoint:
        result.entrypoint = "pytest -q"

    return result, CodeGenMeta(
        provider="huggingface_router",
        model=llm.model,
        tokens_used=usage.total_tokens,
    )


def _has_conftest(artifacts: list[CodeArtifact]) -> bool:
    """True when artifacts include `tests/conftest.py`."""
    for a in artifacts:
        name = a.filename.replace("\\", "/")
        if name == "tests/conftest.py":
            return True
    return False


def _default_conftest(*, headless: bool) -> str:
    """Default Playwright `page` fixture for pytest-based suites."""
    return "\n".join(
        [
            "import pytest",
            "from playwright.sync_api import sync_playwright",
            "",
            "@pytest.fixture()",
            "def page():",
            "    with sync_playwright() as p:",
            f"        browser = p.chromium.launch(headless={headless})",
            "        context = browser.new_context()",
            "        page = context.new_page()",
            "        yield page",
            "        context.close()",
            "        browser.close()",
            "",
        ]
    )
