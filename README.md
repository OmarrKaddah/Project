# Web Testing Agent (Human-in-the-Loop)

Implements the project described in `project_modfied.pdf`: a web-based testing agent that helps a QA engineer **explore a site**, **design tests**, **generate Playwright+Python code**, and **verify runs with evidence**, while showing **response-time + token metrics**.

## What you get
- Web chat UI (Human ↔ Agent) with phase buttons: Explore → Design → Implement → Verify → Reset
- A **visible Playwright browser** (headed by default) so you can watch the agent work
- Structured page model (`artifacts/.../page_model.json`) used as “ground truth”
- Test plan (`artifacts/.../test_plan.json`) that you can edit in the UI
- Generated Playwright+Python test file (`generated_tests/...py`)
- Verification artifacts: step-by-step action log + screenshots (`artifacts/.../verify/`)
- Observability: per-iteration timing + token usage (`artifacts/metrics.jsonl`) and a small metrics panel in the UI

## Prerequisites
- Python 3.10+ (3.11 recommended)

## Setup
Windows (PowerShell):
```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
playwright install
```

## Run
Use the venv Python (avoids `ModuleNotFoundError` from system Python):
```powershell
.\.venv\Scripts\python -m testing_agent
```

Then open `http://127.0.0.1:8000`.

## What to click (required workflow)
1) Enter a URL → **Explore** (creates `artifacts/session_*/page_model.json` + screenshot)
2) **Design** (creates `artifacts/session_*/test_plan.json`, editable in the UI)
3) **Implement** (writes `generated_tests/test_generated_*.py`)
4) **Verify** (creates `artifacts/session_*/verify/verify_report.json` + screenshots)

## Visual context (real-time)
- The UI shows a **Live browser view** image that updates during Explore/Verify.
- The Playwright browser window also opens locally (headed by default).

## Metrics & dashboard
- Main UI shows averages + recent per-iteration metrics (response time + tokens).
- Custom dashboard: `http://127.0.0.1:8000/metrics` (optionally `?session_id=...`).

## LLM options (no paid providers required)
By default the agent runs in deterministic “mock” mode (no external APIs).

### Option A: Ollama (local, recommended)
1) Install Ollama and pull a model (example):
```bash
ollama pull llama3.1
```
2) Run the app with:
```bash
set LLM_PROVIDER=ollama
set OLLAMA_MODEL=llama3.1
set OLLAMA_BASE_URL=http://127.0.0.1:11434
python -m testing_agent
```

### Using a remote Ollama (your own “cloud”)
Run Ollama on a remote machine/VM, ensure port `11434` is reachable, then set:
```bash
set LLM_PROVIDER=ollama
set OLLAMA_MODEL=<your-model>
set OLLAMA_BASE_URL=http://<remote-host>:11434
python -m testing_agent
```

### Option B: Gemini (free tier)
1) Get an API key from Google AI Studio.
2) Run:
```bash
set LLM_PROVIDER=gemini
set GEMINI_API_KEY=YOUR_KEY
set GEMINI_MODEL=gemini-1.5-flash
python -m testing_agent
```

### Option C: Hugging Face Inference API (free tier)
1) Create a Hugging Face access token.
2) Pick an instruction model (example):
```bash
set LLM_PROVIDER=huggingface
set HF_TOKEN=YOUR_TOKEN
set HF_MODEL=mistralai/Mistral-7B-Instruct-v0.2
python -m testing_agent
```

## Notes
- Visible browser: default is headed (`HEADLESS=0`). If you’re on a headless environment, set `HEADLESS=1`.
- Artifacts live under `artifacts/` and are safe to delete between runs.
---

## 🎯 LLM Provider Compliance Statement

**This project fully complies with the "no paid-subscription-only LLM providers" requirement.**

The system works with:
- ✅ **Mock Provider (Default)**: Completely offline, no APIs needed
- ✅ **Ollama**: 100% local, free, open-source models
- ✅ **Gemini Free Tier**: No credit card or paid subscription required
- ✅ **Hugging Face Free Tier**: Community access at no cost

**No paid APIs are required for any functionality.** The system is fully operational using only free options.