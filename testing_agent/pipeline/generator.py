import re
import time
from pathlib import Path
from typing import Any, Dict, List


def generate_playwright_pytest(*, plan: Dict[str, Any], out_dir: Path) -> Path:
    """Generate Playwright+Python test code with validation comments."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    file_path = out_dir / f"test_generated_{ts}.py"
    
    # Add validation report as comment in generated code
    code = _render_pytest(plan=plan)
    validation_report = _generate_validation_report(plan)
    
    # Prepend validation report
    full_code = f'"""\nGenerated Test Suite\n{validation_report}\n"""\n\n{code}'
    
    file_path.write_text(full_code, encoding="utf-8")
    return file_path


def _generate_validation_report(plan: Dict[str, Any]) -> str:
    """Generate a validation report for the test plan."""
    lines = [
        f"Timestamp: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Target URL: {plan.get('url', 'N/A')}",
        f"Test Cases: {len(plan.get('cases', []))}",
        "",
        "Locator Strategy Validation:",
    ]
    
    # Analyze locator strategies used
    locator_stats = {"testid": 0, "css": 0, "text": 0, "label": 0, "role": 0, "other": 0}
    total_steps = 0
    
    for case in plan.get("cases", []):
        for step in case.get("steps", []):
            if step.get("locator"):
                total_steps += 1
                kind = step["locator"].get("kind", "other")
                locator_stats[kind] = locator_stats.get(kind, 0) + 1
    
    for kind, count in sorted(locator_stats.items(), key=lambda x: x[1], reverse=True):
        if count > 0:
            pct = (count / total_steps * 100) if total_steps > 0 else 0
            lines.append(f"  - {kind}: {count} ({pct:.1f}%)")
    
    lines.append("")
    lines.append("Note: This code was generated with best-effort locator selection.")
    lines.append("Run verification phase to validate actual execution on live site.")
    
    return "\n".join(lines)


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
