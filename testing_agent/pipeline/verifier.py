import json
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

from playwright.async_api import expect

from testing_agent.browser import BrowserManager
from testing_agent.utils.filenames import safe_filename


JsonSend = Callable[[Dict[str, Any]], Awaitable[None]]


async def verify_plan(
    *,
    ws_send: JsonSend,
    browser: BrowserManager,
    plan: Dict[str, Any],
    artifacts_dir: Path,
    artifacts_root: Path,
) -> Dict[str, Any]:
    page = await browser.start()
    verify_dir = artifacts_dir / "verify"
    verify_dir.mkdir(parents=True, exist_ok=True)

    cases = plan.get("cases") or []
    overall: Dict[str, Any] = {"status": "passed", "cases": [], "artifacts_dir": str(verify_dir)}

    for case in cases:
        case_id = case.get("id") or "TC"
        safe_case_id = safe_filename(case_id, max_len=40)
        await ws_send({"type": "event", "event": "action", "message": f"Running {case_id}: {case.get('name') or ''}"})
        case_result: Dict[str, Any] = {"id": case_id, "name": case.get("name"), "status": "passed", "steps": []}

        for step_idx, step in enumerate(case.get("steps") or [], start=1):
            action = step.get("action")
            started = time.perf_counter()
            status = "passed"
            error: Optional[str] = None
            safe_action = safe_filename(action or "step", max_len=30)
            screenshot_file = verify_dir / f"{safe_case_id}_s{step_idx:02d}_{safe_action}.png"
            try:
                await _run_step(page=page, step=step)
                await page.wait_for_timeout(250)
                await page.screenshot(path=str(screenshot_file), full_page=True, timeout=10000)
                await ws_send(
                    {
                        "type": "event",
                        "event": "screenshot",
                        "url": _artifact_url(artifacts_root=artifacts_root, path=screenshot_file),
                    }
                )
            except Exception as e:
                status = "failed"
                error = repr(e)
                overall["status"] = "failed"
                try:
                    await page.screenshot(path=str(screenshot_file), full_page=True, timeout=5000)
                except Exception:
                    pass
                await ws_send({"type": "event", "event": "action", "message": f"Step failed: {case_id} #{step_idx} {action}: {error}"})
                break
            finally:
                ended = time.perf_counter()
                case_result["steps"].append(
                    {
                        "idx": step_idx,
                        "action": action,
                        "status": status,
                        "duration_ms": (ended - started) * 1000,
                        "screenshot": str(screenshot_file),
                        "error": error,
                    }
                )

        if any(s["status"] == "failed" for s in case_result["steps"]):
            case_result["status"] = "failed"
        overall["cases"].append(case_result)

    (verify_dir / "verify_report.json").write_text(json.dumps(overall, indent=2), encoding="utf-8")
    return overall


async def _run_step(*, page, step: Dict[str, Any]) -> None:
    action = step.get("action")
    if action == "goto":
        await page.goto(step["url"], wait_until="domcontentloaded")
        return
    if action == "assert_title_non_empty":
        title = await page.title()
        assert title
        return

    locator = None
    if step.get("locator"):
        locator = _locator(page, step["locator"])

    if action == "click":
        await locator.click()
        return
    if action == "fill":
        await locator.fill(str(step.get("text") or ""))
        return
    if action == "assert_visible":
        await expect(locator).to_be_visible()
        return
    if action == "assert_text_contains":
        await expect(locator).to_contain_text(str(step.get("text") or ""))
        return

    raise ValueError(f"Unknown action: {action}")


def _locator(page, spec: Dict[str, Any]):
    kind = (spec or {}).get("kind")
    value = (spec or {}).get("value")
    if kind == "testid":
        return page.get_by_test_id(str(value))
    if kind == "label":
        return page.get_by_label(str(value))
    if kind == "text":
        return page.get_by_text(str(value))
    if kind == "role":
        role = (value or {}).get("role")
        name = (value or {}).get("name")
        if name:
            return page.get_by_role(str(role), name=str(name))
        return page.get_by_role(str(role))
    return page.locator(str(value))


def _artifact_url(*, artifacts_root: Path, path: Path) -> str:
    try:
        rel = path.resolve().relative_to(artifacts_root.resolve())
        return "/artifacts/" + rel.as_posix()
    except Exception:
        return ""
