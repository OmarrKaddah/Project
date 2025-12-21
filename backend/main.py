from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse


from backend.agent.agent import TestingAgent
from backend.agent.verifier import get_runs_dir

load_dotenv()

agent = TestingAgent()


app = FastAPI(
    title="Web Testing Agent Backend",
    description="Human-in-the-loop AI testing agent",
    version="0.1.0",
)

# Allow frontend (Streamlit) to talk to backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten later if needed
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.post("/agent/ping")
def agent_ping(payload: dict):
    """
    Temporary endpoint to verify frontend-backend communication.
    """
    return {
        "message": "Agent is alive",
        "received": payload
    }




@app.post("/agent/run")
def run_agent(payload: dict):
    user_input = payload.get("input", "")
    result = agent.run(user_input)
    return result


@app.post("/agent/reset")
def reset_agent():
    agent.reset()
    return {"status": "ok"}


@app.post("/agent/design")
def design_tests(payload: dict):
    feedback = payload.get("feedback")
    use_llm = bool(payload.get("use_llm", True))
    current_plan = payload.get("current_plan")
    try:
        return agent.design(
            feedback=feedback, use_llm=use_llm, current_plan=current_plan
        )
    except RuntimeError as e:
        # Catch configuration and LLM errors and return proper HTTP error
        error_msg = str(e)
        if "authentication" in error_msg.lower() or "403" in error_msg or "401" in error_msg:
            raise HTTPException(
                status_code=503,
                detail=f"LLM service unavailable: {error_msg}"
            )
        elif "not configured" in error_msg.lower():
            raise HTTPException(
                status_code=503,
                detail=f"LLM service not configured: {error_msg}"
            )
        raise HTTPException(status_code=500, detail=f"Test design failed: {error_msg}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Test design failed: {str(e)}")


@app.post("/agent/implement")
def implement_tests(payload: dict):
    case_ids = payload.get("case_ids") or None
    if case_ids is not None and not isinstance(case_ids, list):
        case_ids = None
    headless = bool(payload.get("headless", False))
    base_url = payload.get("base_url") or None
    use_llm = bool(payload.get("use_llm", True))
    return agent.implement(
        case_ids=case_ids, headless=headless, base_url=base_url, use_llm=use_llm
    )


@app.post("/agent/verify")
def verify_tests(payload: dict):
    timeout_s = int(payload.get("timeout_s", 300) or 300)
    screenshot_mode = str(payload.get("screenshot_mode", "fail") or "fail")
    full_page_screenshots = bool(payload.get("full_page_screenshots", False))
    implementation = payload.get("implementation")
    return agent.verify(
        timeout_s=timeout_s,
        screenshot_mode=screenshot_mode,
        full_page_screenshots=full_page_screenshots,
        implementation=implementation,
    )


@app.post("/agent/verify/autofix")
def verify_autofix(payload: dict):
    timeout_s = int(payload.get("timeout_s", 300) or 300)
    max_attempts = int(payload.get("max_attempts", 2) or 2)
    use_llm = bool(payload.get("use_llm", True))
    screenshot_mode = str(payload.get("screenshot_mode", "fail") or "fail")
    full_page_screenshots = bool(payload.get("full_page_screenshots", False))
    implementation = payload.get("implementation")
    verification = payload.get("verification")
    return agent.autofix_verify(
        timeout_s=timeout_s,
        max_attempts=max_attempts,
        use_llm=use_llm,
        screenshot_mode=screenshot_mode,
        full_page_screenshots=full_page_screenshots,
        implementation=implementation,
        verification=verification,
    )


@app.get("/agent/verify/download/{run_id}")
def download_verify_bundle(run_id: str):
    # Stored under get_runs_dir(...)/<run_id>/results.zip
    import re
    from pathlib import Path

    if not re.fullmatch(r"[0-9a-f]{10}", run_id):
        return {"error": "invalid run_id"}

    root = Path(__file__).resolve().parents[1]
    zip_path = get_runs_dir(workspace_root=root) / run_id / "results.zip"
    if not zip_path.exists():
        # Backward compat for earlier runs stored under the repo.
        legacy = root / "runs" / run_id / "results.zip"
        if legacy.exists():
            zip_path = legacy
    if not zip_path.exists():
        return {"error": "not found"}
    return FileResponse(
        path=str(zip_path),
        filename=f"verify_{run_id}.zip",
        media_type="application/zip",
    )
