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
    page_model: Optional[Dict[str, Any]] = None,
    llm = None,  # Add LLM for intelligent healing
) -> Dict[str, Any]:
    page = await browser.start()
    verify_dir = artifacts_dir / "verify"
    verify_dir.mkdir(parents=True, exist_ok=True)

    cases = plan.get("cases") or []
    overall: Dict[str, Any] = {
        "status": "passed",
        "cases": [],
        "artifacts_dir": str(verify_dir),
        "healing_summary": {"total_healing_attempts": 0, "successful_heals": 0, "failed_heals": 0}
    }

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
                
                # Try to take screenshot, but don't fail the test if it times out
                try:
                    await page.screenshot(path=str(screenshot_file), full_page=False, timeout=20000)
                    await ws_send(
                        {
                            "type": "event",
                            "event": "screenshot",
                            "url": _artifact_url(artifacts_root=artifacts_root, path=screenshot_file),
                        }
                    )
                except Exception as screenshot_error:
                    # Screenshot failed, but don't fail the test step
                    await ws_send({"type": "event", "event": "action", "message": f"⚠️ Screenshot skipped for {case_id} #{step_idx} (timeout)"})
                    pass
                    
            except Exception as e:
                # Try self-healing if we have page_model and this is a locator-based action
                if page_model and step.get("locator") and action in ("click", "fill", "assert_visible", "assert_text_contains"):
                    await ws_send({"type": "event", "event": "action", "message": f"⚠️ Step failed, attempting AI-powered self-healing..."})
                    overall["healing_summary"]["total_healing_attempts"] += 1
                    
                    healed, new_locator, heal_error = await _try_heal_locator(
                        page=page, step=step, page_model=page_model, ws_send=ws_send, llm=llm, error=str(e)
                    )
                    
                    if healed and new_locator:
                        # Retry with healed locator
                        step["locator"] = new_locator
                        try:
                            await _run_step(page=page, step=step)
                            overall["healing_summary"]["successful_heals"] += 1
                            status = "healed"
                            error = f"Original error: {repr(e)}. Healed with: {new_locator}"
                            await ws_send({"type": "event", "event": "action", "message": f"✓ Self-healed {case_id} #{step_idx}"})
                            await page.wait_for_timeout(250)
                            await page.screenshot(path=str(screenshot_file), full_page=False, timeout=20000)
                        except Exception as heal_ex:
                            status = "failed"
                            error = f"Healing failed: {repr(heal_ex)}"
                            overall["healing_summary"]["failed_heals"] += 1
                            overall["status"] = "failed"
                            await ws_send({"type": "event", "event": "action", "message": f"✗ Healing failed: {case_id} #{step_idx}"})
                    else:
                        status = "failed"
                        error = repr(e)
                        overall["healing_summary"]["failed_heals"] += 1
                        overall["status"] = "failed"
                        await ws_send({"type": "event", "event": "action", "message": f"Step failed: {case_id} #{step_idx} {action}: {error}"})
                else:
                    status = "failed"
                    error = repr(e)
                    overall["status"] = "failed"
                    await ws_send({"type": "event", "event": "action", "message": f"Step failed: {case_id} #{step_idx} {action}: {error}"})
                
                try:
                    await page.screenshot(path=str(screenshot_file), full_page=False, timeout=10000)
                except Exception:
                    pass
                
                if status == "failed":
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


async def _try_heal_locator(
    *, page, step: Dict[str, Any], page_model: Dict[str, Any], ws_send: JsonSend, llm=None, error: str = ""
) -> tuple[bool, Optional[Dict[str, Any]], Optional[str]]:
    """
    Attempt to heal a failing locator using AI + alternative locators from page_model.
    Returns: (success, new_locator, error_message)
    """
    original_locator = step.get("locator")
    if not original_locator:
        return False, None, "No locator in step"
    
    # Step 1: Use LLM to analyze the failure and suggest better locators
    if llm:
        await ws_send({"type": "event", "event": "action", "message": "🤖 Asking AI to analyze the failure..."})
        
        # Get current page content for LLM analysis
        page_content = await page.content()
        
        # Find the element in page_model
        target_element = None
        for elem in page_model.get("elements", []):
            if elem.get("best_locator") == original_locator:
                target_element = elem
                break
        
        candidates_info = []
        if target_element:
            candidates = target_element.get("locator_candidates", [])
            candidates_info = [
                f"{c.get('locator', {}).get('kind')}={c.get('locator', {}).get('value')} (score: {c.get('score', 0)})"
                for c in candidates[:10]  # Top 10
            ]
        
        prompt = f"""A test step failed. Help identify the best locator to fix it.

FAILED STEP:
- Action: {step.get('action')}
- Failed Locator: {original_locator.get('kind')}={original_locator.get('value')}
- Error: {error}

AVAILABLE ALTERNATIVE LOCATORS (from exploration):
{chr(10).join(candidates_info) if candidates_info else 'None available'}

CURRENT PAGE SNIPPET (first 3000 chars):
{page_content[:3000]}

TASK:
1. Analyze why the original locator failed
2. Recommend the BEST alternative locator from the list above
3. If none are good, suggest a NEW locator based on the page HTML

Respond in JSON format:
{{
  "analysis": "Why it failed",
  "recommended_locator": {{"kind": "css|text|testid|role", "value": "..."}},
  "confidence": "high|medium|low",
  "reasoning": "Why this locator is better"
}}"""

        try:
            messages = [
                {"role": "system", "content": "You are a web testing expert. Analyze test failures and suggest optimal locators."},
                {"role": "user", "content": prompt}
            ]
            response, _ = await llm.chat(messages=messages, temperature=0.2)
            
            # Parse LLM response
            import re
            response = re.sub(r'[\x00-\x08\x0B-\x0C\x0E-\x1F\x7F]', '', response)
            if "```json" in response:
                response = response.split("```json")[1].split("```")[0].strip()
            elif "```" in response:
                response = response.split("```")[1].split("```")[0].strip()
            
            import json
            llm_suggestion = json.loads(response)
            
            recommended = llm_suggestion.get("recommended_locator")
            if recommended and recommended.get("kind") and recommended.get("value"):
                await ws_send({
                    "type": "event",
                    "event": "action",
                    "message": f"🤖 AI suggests: {recommended.get('kind')}={recommended.get('value')} ({llm_suggestion.get('confidence', 'unknown')} confidence)"
                })
                
                # Try the LLM's recommendation
                try:
                    test_locator = _locator(page, recommended)
                    await test_locator.wait_for(state="attached", timeout=2000)
                    await ws_send({"type": "event", "event": "action", "message": "✓ AI recommendation worked!"})
                    return True, recommended, None
                except Exception as e:
                    await ws_send({"type": "event", "event": "action", "message": f"✗ AI recommendation failed: {str(e)[:100]}"})
        
        except Exception as llm_error:
            await ws_send({"type": "event", "event": "action", "message": f"⚠️ AI analysis failed: {str(llm_error)[:100]}"})
    
    # Step 2: Fall back to trying all candidates from page_model
    target_element = None
    for elem in page_model.get("elements", []):
        if elem.get("best_locator") == original_locator:
            target_element = elem
            break
    
    if not target_element:
        return False, None, "Element not found in page_model"
    
    # Get all locator candidates sorted by score
    candidates = target_element.get("locator_candidates", [])
    if not candidates:
        return False, None, "No alternative locators available"
    
    # Sort by score descending
    sorted_candidates = sorted(candidates, key=lambda x: x.get("score", 0), reverse=True)
    
    await ws_send({"type": "event", "event": "action", "message": f"Trying {len(sorted_candidates)} alternative locators..."})
    
    # Try each candidate
    for idx, candidate in enumerate(sorted_candidates, 1):
        try:
            locator_spec = candidate.get("locator")
            if not locator_spec or locator_spec == original_locator:
                continue
            
            # Test if this locator works
            test_locator = _locator(page, locator_spec)
            await test_locator.wait_for(state="attached", timeout=2000)
            
            # Found a working locator!
            await ws_send({"type": "event", "event": "action", "message": f"✓ Alternative {idx}: {locator_spec.get('kind')}={locator_spec.get('value')}"})
            return True, locator_spec, None
            
        except Exception as e:
            continue
    
    return False, None, "All alternative locators failed"

