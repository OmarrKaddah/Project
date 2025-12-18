import re
import time
from pathlib import Path
from typing import Any, Dict, List


def generate_playwright_pytest(*, plan: Dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    file_path = out_dir / f"test_generated_{ts}.py"
    code = _render_pytest(plan=plan)
    file_path.write_text(code, encoding="utf-8")
    return file_path


def _render_pytest(*, plan: Dict[str, Any]) -> str:
    url = (plan.get("url") or "").strip()
    cases = plan.get("cases") or []
    normalized = _normalize_cases(cases, url=url)
    return "\n".join(
        [
            "import pytest",
            "from playwright.sync_api import expect",
            "",
            "",
            "def _locator(page, spec):",
            "    kind = (spec or {}).get('kind')",
            "    value = (spec or {}).get('value')",
            "    if kind == 'testid':",
            "        return page.get_by_test_id(str(value))",
            "    if kind == 'label':",
            "        return page.get_by_label(str(value))",
            "    if kind == 'text':",
            "        return page.get_by_text(str(value))",
            "    if kind == 'role':",
            "        role = (value or {}).get('role')",
            "        name = (value or {}).get('name')",
            "        if name:",
            "            return page.get_by_role(str(role), name=str(name))",
            "        return page.get_by_role(str(role))",
            "    return page.locator(str(value))",
            "",
            "",
            f"@pytest.mark.parametrize('case', {repr(normalized)})",
            "def test_generated(case, page):",
            "    for step in case['steps']:",
            "        action = step.get('action')",
            "        if action == 'goto':",
            "            page.goto(step['url'], wait_until='domcontentloaded')",
            "            continue",
            "        if action == 'assert_title_non_empty':",
            "            assert page.title()",
            "            continue",
            "        loc = _locator(page, step.get('locator')) if step.get('locator') else None",
            "        if action == 'click':",
            "            loc.click()",
            "            continue",
            "        if action == 'fill':",
            "            loc.fill(str(step.get('text') or ''))",
            "            continue",
            "        if action == 'assert_visible':",
            "            expect(loc).to_be_visible()",
            "            continue",
            "        if action == 'assert_text_contains':",
            "            expect(loc).to_contain_text(str(step.get('text') or ''))",
            "            continue",
            "        raise AssertionError(f\"Unknown action: {action}\")",
            "",
        ]
    )


def _normalize_cases(cases: List[Dict[str, Any]], *, url: str) -> List[Dict[str, Any]]:
    normalized = []
    for idx, c in enumerate(cases, start=1):
        cid = _safe_id(c.get("id") or f"TC{idx}")
        name = c.get("name") or cid
        steps = list(c.get("steps") or [])
        if steps and steps[0].get("action") != "goto" and url:
            steps = [{"action": "goto", "url": url}] + steps
        normalized.append({"id": cid, "name": name, "steps": steps})
    return normalized


def _safe_id(s: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_]+", "_", s).strip("_")
    return s or "TC"
