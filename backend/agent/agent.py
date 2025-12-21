from __future__ import annotations

import base64
import time
from urllib.parse import urlparse

from langfuse import observe

from backend.browser.playwright_runner import PlaywrightRunner
from backend.agent.explorer import PageExplorer
from backend.agent.test_designer import generate_test_plan
from backend.agent.code_generator import generate_playwright_code
from backend.agent.verifier import run_verification
from backend.agent.autofix import analyze_failures, patch_tests_with_llm
from backend.llm.huggingface_router import HuggingFaceRouterClient
from backend.llm.langfuse_client import is_langfuse_enabled


class TestingAgent:
    def __init__(self):
        self.session_state = {}
        self._runner: PlaywrightRunner | None = None

    def reset(self):
        if self._runner is not None:
            self._runner.close()
            self._runner = None
        self.session_state = {}

    @observe(name="phase_1_explore", capture_input=False, capture_output=False)
    def run(self, user_input: str):
        # Phase 1 only: URL exploration
        parsed = urlparse(user_input)
        is_http = parsed.scheme in {"http", "https"} and bool(parsed.netloc)
        is_file = parsed.scheme == "file" and bool(parsed.path)
        is_data = parsed.scheme == "data"
        if not (is_http or is_file or is_data):
            return {
                "error": "Phase 1 requires a URL input"
            }

        if self._runner is None:
            self._runner = PlaywrightRunner(headless=False)
        
        llm = HuggingFaceRouterClient()
        explorer = PageExplorer(llm=llm)

        start = time.time()
        
        try:
            page = self._runner.explore(user_input)
        except Exception as e:
            return {
                "error": f"Failed to load page: {str(e)}",
                "phase": "explore"
            }

        try:
            page_model, meta = explorer.explore_page(page)
        except RuntimeError as e:
            return {
                "error": f"Exploration failed: {str(e)}",
                "phase": "explore"
            }
        except Exception as e:
            return {
                "error": f"Unexpected error during exploration: {str(e)}",
                "phase": "explore"
            }

        self.session_state["page_model"] = page_model

        screenshot_b64 = None
        try:
            screenshot = self._runner.screenshot_bytes(full_page=False)
            if screenshot:
                screenshot_b64 = base64.b64encode(screenshot).decode("ascii")
        except Exception:
            pass

        elapsed_s = time.time() - start

        return {
            "phase": "explore",
            "url": page_model.url,
            "title": page_model.title,
            "elements_found": len(page_model.elements),
            "page_model": page_model.model_dump(),
            "screenshot_b64_jpeg": screenshot_b64,
            "metrics": {
                "response_time_s": elapsed_s,
                "tokens_used": int(meta.get("tokens_used", 0) or 0),
            },
            "llm": {
                "provider": meta.get("provider"),
                "model": meta.get("model"),
            },
        }

    @observe(name="phase_2_design", capture_input=False, capture_output=False)
    def design(
        self,
        *,
        feedback: str | None = None,
        use_llm: bool = True,
        current_plan: dict | None = None,
    ):
        page_model = self.session_state.get("page_model")
        if page_model is None:
            return {"error": "Run Phase 1 exploration first (no page_model in session)."}
        try:
            from backend.models.page_model import PageModel

            page_model = PageModel.model_validate(page_model)
            self.session_state["page_model"] = page_model
        except Exception:
            return {"error": "Stored page_model is incompatible. Re-run Phase 1 exploration."}

        start = time.time()
        llm = HuggingFaceRouterClient() if use_llm else HuggingFaceRouterClient(api_key=None)

        parsed_current_plan = None
        if current_plan:
            try:
                from backend.models.test_plan import TestPlan

                parsed_current_plan = TestPlan.model_validate(current_plan)
            except Exception:
                parsed_current_plan = None
        plan, meta = generate_test_plan(
            page_model=page_model,
            feedback=feedback,
            llm=llm,
            current_plan=parsed_current_plan,
        )
        self.session_state["test_plan"] = plan
        elapsed_s = time.time() - start

        return {
            "phase": "design",
            "test_plan": plan.model_dump(),
            "metrics": {"response_time_s": elapsed_s, "tokens_used": int(meta.get("tokens_used", 0) or 0)},
            "llm": {
                "provider": meta.get("provider"),
                "model": meta.get("model"),
                "error": meta.get("llm_error"),
            },
        }

    @observe(name="phase_3_implement", capture_input=False, capture_output=False)
    def implement(
        self,
        *,
        case_ids: list[str] | None = None,
        headless: bool = False,
        base_url: str | None = None,
        use_llm: bool = True,
    ):
        try:
            from backend.models.page_model import PageModel
            from backend.models.test_plan import TestPlan

            page_model = PageModel.model_validate(self.session_state.get("page_model"))
            test_plan = TestPlan.model_validate(self.session_state.get("test_plan"))
        except Exception:
            return {"error": "Phase 3 requires Phase 1 + Phase 2 (missing or incompatible page_model/test_plan)."}

        start = time.time()
        llm = HuggingFaceRouterClient() if use_llm else HuggingFaceRouterClient(api_key=None)
        result, meta = generate_playwright_code(
            page_model=page_model,
            test_plan=test_plan,
            case_ids=case_ids,
            headless=headless,
            base_url=base_url,
            use_llm=use_llm,
            llm=llm,
        )
        self.session_state["implementation"] = result
        elapsed_s = time.time() - start

        return {
            "phase": "implement",
            "implementation": result.model_dump(),
            "metrics": {"response_time_s": elapsed_s, "tokens_used": int(meta.tokens_used or 0)},
            "llm": {"provider": meta.provider, "model": meta.model, "error": meta.llm_error},
        }

    @observe(name="phase_4_verify", capture_input=False, capture_output=False)
    def verify(
        self,
        *,
        timeout_s: int = 300,
        screenshot_mode: str = "fail",
        full_page_screenshots: bool = False,
        implementation: dict | None = None,
    ):
        if implementation is not None:
            self.session_state["implementation"] = implementation

        stored = self.session_state.get("implementation")
        if stored is None:
            return {"error": "Phase 4 requires Phase 3 implementation output first."}

        try:
            from pathlib import Path

            from backend.models.code_artifact import ImplementationResult

            impl = ImplementationResult.model_validate(stored)
            root = Path(__file__).resolve().parents[2]
        except Exception:
            return {"error": "Stored implementation is incompatible. Re-run Phase 3."}

        start = time.time()
        try:
            result = run_verification(
                artifacts=impl.artifacts,
                workspace_root=root,
                timeout_s=timeout_s,
                screenshot_mode=screenshot_mode,
                full_page_screenshots=full_page_screenshots,
            )
        except Exception as e:
            return {"error": str(e)}

        self.session_state["verification"] = result
        elapsed_s = time.time() - start

        return {
            "phase": "verify",
            "verification": result.model_dump(),
            "metrics": {"response_time_s": elapsed_s, "tokens_used": 0},
        }

    @observe(name="phase_4_autofix", capture_input=False, capture_output=False)
    def autofix_verify(
        self,
        *,
        max_attempts: int = 2,
        timeout_s: int = 300,
        use_llm: bool = True,
        screenshot_mode: str = "fail",
        full_page_screenshots: bool = False,
        implementation: dict | None = None,
        verification: dict | None = None,
    ):
        """
        Phase 4+: if verification failed, analyze failures, optionally patch tests, and rerun.

        This is a "human-in-the-loop" assist feature: it explains why failures happened and
        attempts to fix the test code (not the target website).
        """
        if implementation is not None:
            self.session_state["implementation"] = implementation
        if verification is not None:
            self.session_state["verification"] = verification

        try:
            from pathlib import Path

            from backend.models.autofix import AutoFixAttempt, AutoFixResult
            from backend.models.code_artifact import ImplementationResult
            from backend.models.page_model import PageModel
            from backend.models.test_plan import TestPlan
            from backend.models.verification import VerificationResult

            impl = ImplementationResult.model_validate(self.session_state.get("implementation"))
            ver = VerificationResult.model_validate(self.session_state.get("verification"))
            page_model = None
            test_plan = None
            if "page_model" in self.session_state:
                try:
                    page_model = PageModel.model_validate(self.session_state.get("page_model"))
                except Exception:
                    page_model = None
            if "test_plan" in self.session_state:
                try:
                    test_plan = TestPlan.model_validate(self.session_state.get("test_plan"))
                except Exception:
                    test_plan = None

            root = Path(__file__).resolve().parents[2]
        except Exception:
            return {"error": "Auto-fix requires Phase 3 implementation + Phase 4 verification outputs."}

        attempts: list[AutoFixAttempt] = []
        current_impl = impl
        current_ver = ver

        llm = HuggingFaceRouterClient() if use_llm else HuggingFaceRouterClient(api_key=None)

        for attempt_num in range(1, max(1, max_attempts) + 1):
            findings = analyze_failures(current_ver)

            updated_files: list[str] = []
            provider = "analysis_only"
            model = None
            tokens_used = 0

            # If tests are already passing, stop.
            if current_ver.summary.exit_code == 0:
                attempts.append(
                    AutoFixAttempt(
                        attempt=attempt_num,
                        provider=provider,
                        model=model,
                        tokens_used=tokens_used,
                        analysis=findings,
                        updated_files=updated_files,
                        verification=current_ver,
                    )
                )
                break

            # If we can't or shouldn't patch, return analysis only.
            if not use_llm or not llm.is_configured():
                attempts.append(
                    AutoFixAttempt(
                        attempt=attempt_num,
                        provider=provider,
                        model=model,
                        tokens_used=tokens_used,
                        analysis=findings,
                        updated_files=updated_files,
                        verification=current_ver,
                    )
                )
                break

            # Ask the LLM to patch the tests.
            patched_impl, meta = patch_tests_with_llm(
                llm=llm,
                page_model=page_model,
                test_plan=test_plan,
                implementation=current_impl,
                verification=current_ver,
                findings=findings,
            )
            provider = meta.provider
            model = meta.model
            tokens_used = meta.tokens_used

            # Determine which files were updated (content changed or new file added).
            before = {a.filename.replace("\\", "/"): a.content for a in current_impl.artifacts}
            after = {a.filename.replace("\\", "/"): a.content for a in patched_impl.artifacts}
            changed: set[str] = set()
            for name, content in after.items():
                if before.get(name) != content:
                    changed.add(name)
            updated_files = sorted(changed)
            current_impl = patched_impl

            # Re-run verification with patched tests.
            try:
                new_ver = run_verification(
                    artifacts=current_impl.artifacts,
                    workspace_root=root,
                    timeout_s=timeout_s,
                    screenshot_mode=screenshot_mode,
                    full_page_screenshots=full_page_screenshots,
                )
            except Exception as e:
                # If the re-run itself failed (env), capture as analysis-only.
                current_ver = VerificationResult.model_validate(
                    {
                        "run_id": "autofix_error",
                        "workdir": "",
                        "stdout": "",
                        "stderr": str(e),
                        "summary": {
                            "exit_code": 1,
                            "duration_s": 0.0,
                            "tests": 0,
                            "failures": 0,
                            "errors": 1,
                            "skipped": 0,
                        },
                        "artifacts": [],
                        "zip_path": None,
                    }
                )
            else:
                current_ver = new_ver

            attempts.append(
                AutoFixAttempt(
                    attempt=attempt_num,
                    provider=provider,
                    model=model,
                    tokens_used=tokens_used,
                    analysis=findings,
                    updated_files=updated_files,
                    verification=current_ver,
                )
            )

            if current_ver.summary.exit_code == 0:
                break

        self.session_state["implementation"] = current_impl
        self.session_state["verification"] = current_ver

        return {
            "phase": "autofix",
            "autofix": AutoFixResult(
                attempts=attempts,
                implementation=current_impl,
                final_verification=current_ver,
            ).model_dump(),
        }
