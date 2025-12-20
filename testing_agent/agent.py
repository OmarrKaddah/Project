import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

from testing_agent.browser import BrowserManager
from testing_agent.llm.client import LLMClient
from testing_agent.observability.metrics import MetricsStore
from testing_agent.pipeline.designer import design_tests
from testing_agent.pipeline.explorer import explore_page
from testing_agent.pipeline.generator import generate_playwright_pytest
from testing_agent.pipeline.verifier import verify_plan


JsonSend = Callable[[Dict[str, Any]], Awaitable[None]]


@dataclass
class SessionState:
    session_id: str
    artifacts_dir: Path
    browser: BrowserManager
    llm: LLMClient
    page_model: Optional[Dict[str, Any]] = None
    test_plan: Optional[Dict[str, Any]] = None
    generated_test_file: Optional[Path] = None
    chat_history: list[dict[str, str]] = field(default_factory=list)


class Agent:
    def __init__(self, artifacts_dir: Path, metrics: MetricsStore) -> None:
        self._artifacts_dir = artifacts_dir
        self._metrics = metrics
        self._sessions: Dict[str, SessionState] = {}

    def new_session(self) -> str:
        session_id = uuid.uuid4().hex[:10]
        session_dir = self._artifacts_dir / f"session_{session_id}"
        session_dir.mkdir(parents=True, exist_ok=True)
        browser = BrowserManager(artifacts_dir=session_dir)
        llm = LLMClient.from_env()
        state = SessionState(
            session_id=session_id,
            artifacts_dir=session_dir,
            browser=browser,
            llm=llm,
        )
        self._sessions[session_id] = state
        print(f"[Session {session_id}] Using LLM provider: {llm.provider_name} (model: {llm.model_name})")
        return session_id

    async def close_session(self, session_id: str) -> None:
        state = self._sessions.get(session_id)
        if not state:
            return
        await state.browser.close()
        self._sessions.pop(session_id, None)

    async def handle(self, ws_send: JsonSend, session_id: str, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        state = self._sessions.get(session_id)
        if not state:
            return {"type": "error", "message": "Unknown session. Refresh the page."}
        
        # Send LLM provider info on first message
        if msg.get("type") == "get_session_info":
            return {
                "type": "session_info",
                "llm_provider": state.llm.provider_name,
                "llm_model": state.llm.model_name,
            }

        msg_type = msg.get("type")
        if msg_type == "command":
            return await self._handle_command(ws_send, state, msg)
        if msg_type == "chat":
            return await self._handle_chat(ws_send, state, msg.get("text", ""))
        return {"type": "error", "message": f"Unknown message type: {msg_type}"}

    async def _handle_command(self, ws_send: JsonSend, state: SessionState, msg: Dict[str, Any]) -> Dict[str, Any]:
        command = (msg.get("command") or "").strip().lower()

        if command == "reset":
            await ws_send({"type": "event", "event": "action", "message": "Resetting session state..."})
            await state.browser.close()
            state.page_model = None
            state.test_plan = None
            state.generated_test_file = None
            state.chat_history.clear()
            self._metrics.reset_session(state.session_id)
            return {
                "type": "assistant",
                "message": "Reset complete. Provide a URL and click Explore.",
                "metrics": self._metrics.summary(session_id=state.session_id),
            }

        if command == "set_plan":
            plan_json = msg.get("plan_json")
            if not isinstance(plan_json, dict):
                return {"type": "error", "message": "plan_json must be an object."}
            state.test_plan = plan_json
            (state.artifacts_dir / "test_plan.json").write_text(json.dumps(plan_json, indent=2), encoding="utf-8")
            return {
                "type": "assistant",
                "message": "Plan updated.",
                "plan_json": plan_json,
                "metrics": self._metrics.summary(session_id=state.session_id),
            }

        started = time.perf_counter()
        tokens_in = 0
        tokens_out = 0
        model = state.llm.model_name
        try:
            if command == "explore":
                url = (msg.get("url") or "").strip()
                if not url:
                    return {"type": "error", "message": "Missing url."}
                if "://" not in url:
                    url = "https://" + url
                await ws_send({"type": "event", "event": "action", "message": f"Launching browser and navigating to {url}..."})
                page_model, usage = await explore_page(ws_send=ws_send, browser=state.browser, url=url, llm=state.llm)
                tokens_in += usage.get("tokens_in", 0)
                tokens_out += usage.get("tokens_out", 0)
                state.page_model = page_model
                (state.artifacts_dir / "page_model.json").write_text(json.dumps(page_model, indent=2), encoding="utf-8")
                screenshot_path = page_model.get("screenshot")
                if screenshot_path:
                    await ws_send(
                        {
                            "type": "event",
                            "event": "screenshot",
                            "url": self._artifact_url(Path(screenshot_path)),
                        }
                    )
                message = f"Exploration complete: captured {len(page_model.get('elements', []))} element candidates."
                return {
                    "type": "assistant",
                    "message": message,
                    "output": page_model,
                    "metrics": self._metrics.summary(session_id=state.session_id),
                }

            if command == "design":
                if not state.page_model:
                    return {"type": "error", "message": "Run Explore first."}
                await ws_send({"type": "event", "event": "action", "message": "Designing test cases from page model..."})
                plan, usage = await design_tests(ws_send=ws_send, llm=state.llm, page_model=state.page_model)
                tokens_in += usage.get("tokens_in", 0)
                tokens_out += usage.get("tokens_out", 0)
                state.test_plan = plan
                (state.artifacts_dir / "test_plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
                return {
                    "type": "assistant",
                    "message": f"Proposed {len(plan.get('cases', []))} test case(s). Give feedback in chat to modify (e.g., 'add negative test cases'), or proceed to Implement.",
                    "plan_json": plan,
                    "output": plan,
                    "metrics": self._metrics.summary(session_id=state.session_id),
                }

            if command == "implement":
                if not state.test_plan:
                    return {"type": "error", "message": "Run Design (or set a plan) first."}
                await ws_send({"type": "event", "event": "action", "message": "Generating Playwright+Python tests..."})
                out_dir = Path("generated_tests").resolve()
                out_dir.mkdir(parents=True, exist_ok=True)
                test_file = generate_playwright_pytest(plan=state.test_plan, out_dir=out_dir)
                state.generated_test_file = test_file
                await ws_send({"type": "event", "event": "action", "message": f"Generated: {test_file}"})
                return {
                    "type": "assistant",
                    "message": f"Generated test code at: {test_file}",
                    "output": {"generated_test_file": str(test_file)},
                    "metrics": self._metrics.summary(session_id=state.session_id),
                }

            if command == "verify":
                if not state.test_plan:
                    return {"type": "error", "message": "Run Design (or set a plan) first."}
                await ws_send({"type": "event", "event": "action", "message": "Replaying test plan in the visible browser and capturing evidence..."})
                report = await verify_plan(
                    ws_send=ws_send,
                    browser=state.browser,
                    plan=state.test_plan,
                    artifacts_dir=state.artifacts_dir,
                    artifacts_root=self._artifacts_dir,
                    page_model=state.page_model,  # Pass page_model for self-healing
                    llm=state.llm,  # Pass LLM for AI-powered healing
                )
                
                # Report healing stats
                healing = report.get("healing_summary", {})
                if healing.get("total_healing_attempts", 0) > 0:
                    msg = f"🔧 Self-healed {healing.get('successful_heals', 0)}/{healing.get('total_healing_attempts', 0)} test step(s)"
                    await ws_send({"type": "event", "event": "action", "message": msg})
                
                return {
                    "type": "assistant",
                    "message": f"Verification finished: {report.get('status')}. Artifacts: {report.get('artifacts_dir')}",
                    "output": report,
                    "metrics": self._metrics.summary(session_id=state.session_id),
                }

            return {"type": "error", "message": f"Unknown command: {command}"}
        except Exception as e:
            await ws_send({"type": "event", "event": "action", "message": f"{command} failed: {e!r}"})
            return {"type": "error", "message": f"{command} failed: {e!r}"}
        finally:
            ended = time.perf_counter()
            self._metrics.log_iteration(
                session_id=state.session_id,
                phase=command,
                duration_ms=(ended - started) * 1000,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                model=model,
            )
            await ws_send({"type": "event", "event": "metrics", "metrics": self._metrics.summary(session_id=state.session_id)})

    async def _handle_chat(self, ws_send: JsonSend, state: SessionState, text: str) -> Dict[str, Any]:
        text = (text or "").strip()
        if not text:
            return {"type": "error", "message": "Empty chat message."}

        state.chat_history.append({"role": "user", "content": text})

        if state.test_plan:
            await ws_send({"type": "event", "event": "action", "message": "Applying feedback to the existing test plan..."})
            started = time.perf_counter()
            updated, usage = await design_tests(
                ws_send=ws_send,
                llm=state.llm,
                page_model=state.page_model or {"url": state.test_plan.get("url")},
                existing_plan=state.test_plan,
                feedback=text,
            )
            ended = time.perf_counter()
            state.test_plan = updated
            (state.artifacts_dir / "test_plan.json").write_text(json.dumps(updated, indent=2), encoding="utf-8")
            self._metrics.log_iteration(
                session_id=state.session_id,
                phase="chat_refine",
                duration_ms=(ended - started) * 1000,
                tokens_in=usage.get("tokens_in", 0),
                tokens_out=usage.get("tokens_out", 0),
                model=state.llm.model_name,
            )
            return {
                "type": "assistant",
                "message": "Updated the plan based on your feedback. Send more feedback to refine further, or proceed to Implement/Verify.",
                "plan_json": updated,
                "output": updated,
                "metrics": self._metrics.summary(session_id=state.session_id),
            }

        return {
            "type": "assistant",
            "message": "Use the phase buttons: Explore a URL first, then Design/Implement/Verify. If you want, tell me the target site and what features matter most.",
            "metrics": self._metrics.summary(session_id=state.session_id),
        }

    def _artifact_url(self, path: Path) -> str:
        try:
            rel = path.resolve().relative_to(self._artifacts_dir.resolve())
            return "/artifacts/" + rel.as_posix()
        except Exception:
            return ""
