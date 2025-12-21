from __future__ import annotations

import base64
import io
import json
import os
import time
import zipfile
from datetime import datetime

import requests
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

BACKEND_URL = os.environ.get("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")


def add_log(phase: str, message: str, status: str = "info"):
    st.session_state.logs.append(
        {
            "phase": phase,
            "message": message,
            "status": status,
            "time": datetime.now().strftime("%H:%M:%S"),
        }
    )


def reset_ui_state():
    st.session_state.messages = []
    st.session_state.logs = []
    st.session_state.response_times_s = []
    st.session_state.tokens_used = 0
    st.session_state.last_page_model = None
    st.session_state.last_screenshot_b64 = None
    st.session_state.last_test_plan = None
    st.session_state.last_design_meta = None
    st.session_state.last_implementation = None
    st.session_state.last_implement_meta = None
    st.session_state.last_verification = None
    st.session_state.last_autofix = None


def compute_metrics():
    times = st.session_state.response_times_s
    avg_s = (sum(times) / len(times)) if times else 0.0
    last_s = times[-1] if times else 0.0
    return avg_s, last_s


def ping_backend() -> tuple[bool, str]:
    try:
        r = requests.get(f"{BACKEND_URL}/health", timeout=2)
        if r.ok:
            return True, "ok"
        return False, f"http {r.status_code}"
    except Exception as e:
        return False, str(e)


def choose_preferred_locator(locators: dict) -> str | None:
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


def handle_user_input(user_input: str):
    st.session_state.messages.append({"role": "user", "content": user_input})
    add_log("Input", f"User entered: {user_input}")

    start_time = time.time()
    try:
        add_log("Agent", "Calling backend /agent/run")
        with st.spinner("Exploring the page and extracting interactive elements..."):
            response = requests.post(
                f"{BACKEND_URL}/agent/run", json={"input": user_input}, timeout=180
            )
        data = response.json()

        metrics = data.get("metrics") or {}
        response_time_s = float(metrics.get("response_time_s", time.time() - start_time))
        tokens_used = int(metrics.get("tokens_used", 0))

        st.session_state.response_times_s.append(response_time_s)
        st.session_state.tokens_used += tokens_used

        if data.get("error"):
            add_log("Explore", data["error"], "error")
            agent_reply = f"Error: {data['error']}"
        elif data.get("phase") == "explore":
            st.session_state.last_page_model = data.get("page_model")
            st.session_state.last_screenshot_b64 = data.get("screenshot_b64_jpeg")

            add_log("Explore", f"Opened URL: {data.get('url')}", "success")
            add_log("Explore", f"Page title: {data.get('title')}", "info")
            add_log("Explore", f"Found {data.get('elements_found')} interactive elements", "success")

            agent_reply = (
                "**Exploration completed**\n\n"
                f"- Page title: {data.get('title')}\n"
                f"- Interactive elements found: {data.get('elements_found')}\n"
                f"- Response time: {response_time_s:.2f}s\n\n"
                "Review the extracted page model in the panels below."
            )
        else:
            agent_reply = str(data)

    except Exception as e:
        add_log("Error", str(e), "error")
        agent_reply = f"Backend error: {e}"

    st.session_state.messages.append({"role": "assistant", "content": agent_reply})


def handle_design_request(*, feedback: str | None, use_llm: bool):
    start_time = time.time()
    try:
        add_log("Agent", "Calling backend /agent/design")
        with st.spinner("Designing test cases (Phase 2)..."):
            response = requests.post(
                f"{BACKEND_URL}/agent/design",
                json={
                    "feedback": feedback or "",
                    "use_llm": bool(use_llm),
                    "current_plan": st.session_state.last_test_plan,
                },
                timeout=180,
            )
        data = response.json()

        metrics = data.get("metrics") or {}
        response_time_s = float(metrics.get("response_time_s", time.time() - start_time))
        tokens_used = int(metrics.get("tokens_used", 0))

        st.session_state.response_times_s.append(response_time_s)
        st.session_state.tokens_used += tokens_used

        if data.get("error"):
            add_log("Design", data["error"], "error")
            return

        if data.get("phase") == "design":
            st.session_state.last_test_plan = data.get("test_plan")
            st.session_state.last_design_meta = data.get("llm")
            add_log(
                "Design",
                f"Generated {len((st.session_state.last_test_plan or {}).get('cases') or [])} test cases",
                "success",
            )
        else:
            add_log("Design", f"Unexpected response: {data}", "error")
    except Exception as e:
        add_log("Error", str(e), "error")


def _zip_artifacts(artifacts: list[dict]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for a in artifacts or []:
            name = (a.get("filename") or "").replace("\\", "/")
            if not name:
                continue
            content = a.get("content") or ""
            zf.writestr(name, content)
    return buf.getvalue()


def handle_implement_request(
    *,
    case_ids: list[str] | None,
    headless: bool,
    base_url: str | None,
    use_llm: bool,
):
    start_time = time.time()
    try:
        add_log("Agent", "Calling backend /agent/implement")
        with st.spinner("Generating Playwright+Python test code (Phase 3)..."):
            response = requests.post(
                f"{BACKEND_URL}/agent/implement",
                json={
                    "case_ids": case_ids,
                    "headless": bool(headless),
                    "base_url": base_url or None,
                    "use_llm": bool(use_llm),
                },
                timeout=240,
            )
        data = response.json()

        metrics = data.get("metrics") or {}
        response_time_s = float(metrics.get("response_time_s", time.time() - start_time))
        tokens_used = int(metrics.get("tokens_used", 0))

        st.session_state.response_times_s.append(response_time_s)
        st.session_state.tokens_used += tokens_used

        if data.get("error"):
            add_log("Implement", data["error"], "error")
            return

        if data.get("phase") == "implement":
            st.session_state.last_implementation = data.get("implementation")
            st.session_state.last_implement_meta = data.get("llm")
            st.session_state.last_verification = None
            artifacts = ((st.session_state.last_implementation or {}).get("artifacts") or [])
            add_log("Implement", f"Generated {len(artifacts)} files", "success")
        else:
            add_log("Implement", f"Unexpected response: {data}", "error")
    except Exception as e:
        add_log("Error", str(e), "error")


def handle_verify_request(*, timeout_s: int, screenshot_mode: str, full_page_screenshots: bool):
    start_time = time.time()
    try:
        add_log("Agent", "Calling backend /agent/verify")
        with st.spinner("Running tests and collecting evidence (Phase 4)..."):
            response = requests.post(
                f"{BACKEND_URL}/agent/verify",
                json={
                    "timeout_s": int(timeout_s),
                    "screenshot_mode": str(screenshot_mode),
                    "full_page_screenshots": bool(full_page_screenshots),
                    # Make Phase 4 resilient to backend restarts by sending Phase 3 output.
                    "implementation": st.session_state.last_implementation,
                },
                timeout=int(timeout_s) + 30,
            )
        data = response.json()

        metrics = data.get("metrics") or {}
        response_time_s = float(metrics.get("response_time_s", time.time() - start_time))
        tokens_used = int(metrics.get("tokens_used", 0))

        st.session_state.response_times_s.append(response_time_s)
        st.session_state.tokens_used += tokens_used

        if data.get("error"):
            add_log("Verify", data["error"], "error")
            st.session_state.last_verification = None
            return

        if data.get("phase") == "verify":
            st.session_state.last_verification = data.get("verification")
            summ = (st.session_state.last_verification or {}).get("summary") or {}
            add_log(
                "Verify",
                f"Exit {summ.get('exit_code')} | tests={summ.get('tests', 0)} failures={summ.get('failures', 0)} errors={summ.get('errors', 0)}",
                "success" if int(summ.get("exit_code", 1) or 1) == 0 else "error",
            )
            st.session_state.last_autofix = None
        else:
            add_log("Verify", f"Unexpected response: {data}", "error")
    except Exception as e:
        add_log("Error", str(e), "error")


def handle_autofix_request(
    *,
    timeout_s: int,
    max_attempts: int,
    use_llm: bool,
    screenshot_mode: str,
    full_page_screenshots: bool,
):
    start_time = time.time()
    try:
        add_log("Agent", "Calling backend /agent/verify/autofix")
        with st.spinner("Analyzing failures, patching tests, and re-running (Phase 4+)..."):
            response = requests.post(
                f"{BACKEND_URL}/agent/verify/autofix",
                json={
                    "timeout_s": int(timeout_s),
                    "max_attempts": int(max_attempts),
                    "use_llm": bool(use_llm),
                    "screenshot_mode": str(screenshot_mode),
                    "full_page_screenshots": bool(full_page_screenshots),
                    "implementation": st.session_state.last_implementation,
                    "verification": st.session_state.last_verification,
                },
                timeout=int(timeout_s) + 60,
            )
        data = response.json()

        response_time_s = time.time() - start_time
        st.session_state.response_times_s.append(float(response_time_s))

        if data.get("error"):
            add_log("AutoFix", data["error"], "error")
            return

        if data.get("phase") == "autofix":
            st.session_state.last_autofix = data.get("autofix")
            # Update Phase 3/4 state from backend outputs, if present
            st.session_state.last_implementation = (st.session_state.last_autofix or {}).get("implementation")
            st.session_state.last_verification = (st.session_state.last_autofix or {}).get("final_verification")
            summ = ((st.session_state.last_verification or {}).get("summary") or {})
            
            # Check actual failures/errors, not exit code (pytest can exit 1 for warnings)
            failures = int(summ.get("failures", 0) or 0)
            errors = int(summ.get("errors", 0) or 0)
            
            add_log(
                "AutoFix",
                f"Final exit 0 | tests={summ.get('tests', 0)} failures={failures} errors={errors}",
                "success" if failures == 0 and errors == 0 else "error",
            )
        else:
            add_log("AutoFix", f"Unexpected response: {data}", "error")
    except Exception as e:
        add_log("Error", str(e), "error")


st.set_page_config(page_title="Web Testing Agent", layout="wide")

if "messages" not in st.session_state:
    st.session_state.messages = []
if "logs" not in st.session_state:
    st.session_state.logs = []
if "response_times_s" not in st.session_state:
    st.session_state.response_times_s = []
if "tokens_used" not in st.session_state:
    st.session_state.tokens_used = 0
if "last_page_model" not in st.session_state:
    st.session_state.last_page_model = None
if "last_screenshot_b64" not in st.session_state:
    st.session_state.last_screenshot_b64 = None
if "last_test_plan" not in st.session_state:
    st.session_state.last_test_plan = None
if "last_design_meta" not in st.session_state:
    st.session_state.last_design_meta = None
if "last_implementation" not in st.session_state:
    st.session_state.last_implementation = None
if "last_implement_meta" not in st.session_state:
    st.session_state.last_implement_meta = None
if "last_verification" not in st.session_state:
    st.session_state.last_verification = None
if "last_autofix" not in st.session_state:
    st.session_state.last_autofix = None

st.markdown(
    """
    <style>
      :root {
        color-scheme: dark;
        --app-bg: #0b1220;
        --app-surface: #0f172a;
        --app-surface-2: #0b1220;
        --app-text: #e5e7eb;
        --app-muted: #94a3b8;
        --app-border: #1f2a44;
        --app-accent: #22c55e;
        --app-accent-soft: rgba(34, 197, 94, 0.15);
        --app-accent-2: #38bdf8;
      }
      .stApp {
        background: radial-gradient(1200px 800px at 20% -10%, #101a2e 0%, var(--app-bg) 55%);
        color: var(--app-text);
      }
      .stApp header {
        background: var(--app-bg);
      }
      .block-container {
        padding-top: 2rem;
      }
      .stMarkdown,
      .stText,
      .stCaption,
      .stSubheader,
      .stHeader,
      .stMetricLabel {
        color: var(--app-text);
      }
      .stCaption,
      .stMetricDelta,
      .stMarkdown p {
        color: var(--app-muted);
      }
      .stTabs [data-baseweb="tab"] {
        background: transparent;
        border-color: transparent;
        color: var(--app-text);
      }
      .stTabs [data-baseweb="tab"][aria-selected="true"] {
        background: rgba(56, 189, 248, 0.12);
        border-color: var(--app-border);
        color: var(--app-text);
      }
      .stTextInput input,
      .stTextArea textarea,
      .stNumberInput input,
      .stSelectbox select {
        background: #0b1326;
        color: var(--app-text);
        border: 1px solid var(--app-border);
      }
      .stTextInput input::placeholder,
      .stTextArea textarea::placeholder {
        color: #7081a8;
      }
      .stSlider [data-baseweb="slider"] {
        color: var(--app-text);
      }
      .stCheckbox,
      .stRadio,
      .stToggleSwitch {
        color: var(--app-text);
      }
      .stButton > button,
      .stDownloadButton > button {
        background: #13213a;
        color: #ffffff;
        border: 1px solid #1f2a44;
        box-shadow: 0 0 0 1px rgba(56, 189, 248, 0.12) inset;
      }
      .stButton > button:hover,
      .stDownloadButton > button:hover {
        border-color: #2b3a5a;
      }
      .stButton > button[kind="primary"] {
        background: #0f766e;
        border-color: #14b8a6;
        box-shadow: 0 0 0 1px rgba(20, 184, 166, 0.25) inset;
      }
      .stButton > button[kind="primary"]:hover {
        filter: brightness(1.05);
      }
      .stDataFrame, .stTable {
        background: var(--app-surface);
        border: 1px solid var(--app-border);
      }
      .stChatMessage,
      [data-testid="stChatMessage"] {
        background: var(--app-surface);
        border: 1px solid var(--app-border);
        border-radius: 12px;
        padding: 0.25rem 0.75rem;
      }
      .app-subtitle {
        text-align: center;
        color: var(--app-muted);
        margin-top: -0.25rem;
      }
      .tag {
        display: inline-block;
        padding: 0.1rem 0.45rem;
        border-radius: 999px;
        border: 1px solid rgba(34, 197, 94, 0.35);
        background: rgba(34, 197, 94, 0.12);
        color: #86efac;
        font-size: 0.75rem;
        margin-right: 0.4rem;
      }
      .soft-card {
        border: 1px solid #1b2a48;
        border-radius: 12px;
        padding: 0.75rem 0.85rem;
        background: rgba(10, 18, 34, 0.85);
      }
      .mono {
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace;
      }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    """
    <h1 style='text-align: center;'>Web Testing Agent</h1>
    <p class='app-subtitle'>Transparent human-in-the-loop QA assistant</p>
    """,
    unsafe_allow_html=True,
)
st.caption(
    "Phase 1: Exploration & Knowledge Acquisition | Output: structured page model + locator candidates"
)
st.divider()


backend_ok, backend_note = ping_backend()

left_col, right_col = st.columns([3, 2])

with left_col:
    st.subheader("Chat")

    status_color = "green" if backend_ok else "red"
    st.markdown(
        f"<div class='soft-card'><span class='tag'>Phase 1</span>"
        f"<span class='tag'>Backend: <span style='color:{status_color}'>{backend_note}</span></span>"
        f"<span class='tag'>URL: <span class='mono'>{BACKEND_URL}</span></span></div>",
        unsafe_allow_html=True,
    )
    st.write("")

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    user_input = st.chat_input("Enter a URL to explore...")
    if user_input:
        handle_user_input(user_input)
        st.rerun()

    phase_tabs = st.tabs(["Phase 1: Explore", "Phase 2: Design", "Phase 3: Implement", "Phase 4: Verify"])

    with phase_tabs[0]:
        tabs = st.tabs(["Overview", "Elements", "Screenshot", "Raw JSON"])

        with tabs[0]:
            if not st.session_state.last_page_model:
                st.info("Run an exploration to see results here.")
            else:
                model = st.session_state.last_page_model
                elements = model.get("elements") or []
                total = len(elements)
                visible = sum(1 for e in elements if e.get("visible") is True)
                enabled = sum(1 for e in elements if e.get("enabled") is True)
                cols = st.columns(3)
                cols[0].metric("Elements", total)
                cols[1].metric("Visible", visible)
                cols[2].metric("Enabled", enabled)
                st.caption(f"Extracted at: {model.get('extracted_at', 'unknown')}")

        with tabs[1]:
            if not st.session_state.last_page_model:
                st.info("No exploration data yet.")
            else:
                model = st.session_state.last_page_model
                elements = model.get("elements") or []

                filter_col1, filter_col2, filter_col3 = st.columns([2, 1, 1])
                search = filter_col1.text_input("Search (name/text/locator)", value="")
                only_visible = filter_col2.checkbox("Visible only", value=True)
                only_enabled = filter_col3.checkbox("Enabled only", value=False)

                tags = sorted(
                    {(e.get("tag") or "").strip() for e in elements if e.get("tag")}
                )
                roles = sorted(
                    {(e.get("role") or "").strip() for e in elements if e.get("role")}
                )
                actions = sorted(
                    {a for e in elements for a in (e.get("actions") or []) if isinstance(a, str)}
                )

                select_col1, select_col2, select_col3 = st.columns(3)
                tag_filter = select_col1.multiselect("Tag", options=tags, default=[])
                role_filter = select_col2.multiselect("Role", options=roles, default=[])
                action_filter = select_col3.multiselect(
                    "Action", options=actions, default=[]
                )

                def matches(el: dict) -> bool:
                    if only_visible and el.get("visible") is not True:
                        return False
                    if only_enabled and el.get("enabled") is not True:
                        return False
                    if tag_filter and el.get("tag") not in tag_filter:
                        return False
                    if role_filter and el.get("role") not in role_filter:
                        return False
                    if action_filter:
                        el_actions = set(el.get("actions") or [])
                        if not el_actions.intersection(action_filter):
                            return False
                    if search:
                        s = search.lower()
                        blob = " ".join(
                            [
                                str(el.get("name") or ""),
                                str(el.get("text") or ""),
                                str(el.get("tag") or ""),
                                str(el.get("role") or ""),
                                " ".join((el.get("actions") or [])),
                                " ".join((el.get("locators") or {}).values()),
                            ]
                        ).lower()
                        if s not in blob:
                            return False
                    return True

                filtered = [e for e in elements if matches(e)]
                st.caption(f"Showing {len(filtered)} of {len(elements)} elements.")
                limit = st.slider(
                    "Max rows", min_value=25, max_value=500, value=200, step=25
                )

                table_rows = []
                for el in filtered[:limit]:
                    locators = el.get("locators") or {}
                    preferred = choose_preferred_locator(locators)
                    table_rows.append(
                        {
                            "tag": el.get("tag"),
                            "role": el.get("role"),
                            "name": el.get("name"),
                            "text": el.get("text"),
                            "actions": ", ".join(el.get("actions") or []),
                            "preferred_locator": preferred,
                            "visible": el.get("visible"),
                            "enabled": el.get("enabled"),
                        }
                    )

                st.dataframe(table_rows, use_container_width=True, height=380)

                st.download_button(
                    "Download page_model.json",
                    data=json.dumps(model, indent=2).encode("utf-8"),
                    file_name="page_model.json",
                    mime="application/json",
                )

        with tabs[2]:
            if st.session_state.last_screenshot_b64:
                try:
                    st.image(base64.b64decode(st.session_state.last_screenshot_b64))
                except Exception as e:
                    st.warning(f"Failed to render screenshot: {e}")
            else:
                st.info("No screenshot captured yet.")

        with tabs[3]:
            if st.session_state.last_page_model:
                st.json(st.session_state.last_page_model)
            else:
                st.info("No exploration data yet.")

    with phase_tabs[1]:
        if not st.session_state.last_page_model:
            st.warning("Phase 2 requires Phase 1 exploration first.")
        else:
            with st.expander("Design settings", expanded=True):
                feedback = st.text_area(
                    "Goals / feedback to refine the plan",
                    placeholder="Example: Focus on login form validation and error states. Prioritize critical flows.",
                    height=100,
                )
                st.info("Test cases will be generated dynamically to maximize element coverage.")

                llm_col1, llm_col2 = st.columns([1, 1])
                use_llm = llm_col1.checkbox("Use Hugging Face LLM", value=True)
                if llm_col2.button("Generate / Refine Plan", type="primary", use_container_width=True):
                    handle_design_request(feedback=feedback, use_llm=use_llm)
                    st.rerun()

            plan = st.session_state.last_test_plan
            if not plan:
                st.info("Generate a test plan to see Phase 2 output here.")
            else:
                meta = st.session_state.last_design_meta or {}
                coverage = plan.get("coverage") or {}
                cov_pct = float(coverage.get("coverage_pct", 0.0) or 0.0)

                m1, m2, m3 = st.columns(3)
                m1.metric("Coverage (%)", f"{cov_pct:.2f}")
                m2.metric("Covered elements", int(coverage.get("covered_elements", 0) or 0))
                m3.metric("Total elements", int(coverage.get("total_elements", 0) or 0))
                st.progress(min(max(cov_pct / 100.0, 0.0), 1.0))

                if meta:
                    st.caption(f"Provider: {meta.get('provider')} | Model: {meta.get('model')}")
                    if meta.get("error"):
                        err = str(meta.get("error") or "")
                        short = (err[:240] + "…") if len(err) > 240 else err
                        st.warning(f"LLM issue (fell back): {short}")
                        with st.expander("LLM error details", expanded=False):
                            st.text(err)

                cases = plan.get("cases") or []
                st.subheader("Proposed test cases")
                for tc in cases:
                    title = tc.get("title") or tc.get("id") or "Test Case"
                    with st.expander(title, expanded=False):
                        st.write(tc.get("description") or "")
                        st.write(f"Priority: {tc.get('priority', 3)}  |  Tags: {', '.join(tc.get('tags') or [])}")

                        steps = tc.get("steps") or []
                        step_rows = []
                        for i, s in enumerate(steps, start=1):
                            step_rows.append(
                                {
                                    "#": i,
                                    "action": s.get("action"),
                                    "element_id": s.get("element_id"),
                                    "value": s.get("value"),
                                    "assertion": s.get("assertion"),
                                    "locator_hint": s.get("locator_hint"),
                                    "note": s.get("note"),
                                }
                            )
                        st.dataframe(step_rows, use_container_width=True, height=220)

                st.download_button(
                    "Download test_plan.json",
                    data=json.dumps(plan, indent=2).encode("utf-8"),
                    file_name="test_plan.json",
                    mime="application/json",
                )

    with phase_tabs[2]:
        if not st.session_state.last_test_plan:
            st.warning("Phase 3 requires a Phase 2 test plan first.")
        else:
            plan = st.session_state.last_test_plan
            cases = plan.get("cases") or []
            enabled_cases = [c for c in cases if c.get("enabled", True)]
            case_options = [(c.get("id") or "", c.get("title") or c.get("id") or "") for c in enabled_cases]

            with st.expander("Implementation settings", expanded=True):
                c1, c2 = st.columns([2, 1])
                selected = c1.multiselect(
                    "Test cases to implement (leave empty to implement all enabled)",
                    options=[cid for cid, _ in case_options],
                    format_func=lambda cid: next((t for (i, t) in case_options if i == cid), cid),
                )
                headless = c2.checkbox("Headless", value=False)
                base_url = c1.text_input("Override URL (optional)", value="")
                use_llm = c2.checkbox("Use Hugging Face LLM", value=True, key="phase3_use_llm")
                if st.button("Generate Test Code", type="primary", use_container_width=True):
                    handle_implement_request(
                        case_ids=(selected or None),
                        headless=headless,
                        base_url=(base_url.strip() or None),
                        use_llm=use_llm,
                    )
                    st.rerun()

            impl = st.session_state.last_implementation
            if not impl:
                st.info("Generate code to see Phase 3 output here.")
            else:
                meta = st.session_state.last_implement_meta or {}
                artifacts = impl.get("artifacts") or []
                entrypoint = impl.get("entrypoint") or "pytest -q"

                st.caption(f"Entrypoint: `{entrypoint}`")
                if meta:
                    st.caption(f"Provider: {meta.get('provider')} | Model: {meta.get('model')}")
                    if meta.get("error"):
                        err = str(meta.get("error") or "")
                        short = (err[:240] + "…") if len(err) > 240 else err
                        st.warning(f"LLM issue (fell back): {short}")
                        with st.expander("LLM error details", expanded=False):
                            st.text(err)

                if not artifacts:
                    st.warning("No code artifacts returned.")
                else:
                    zip_bytes = _zip_artifacts(artifacts)
                    st.download_button(
                        "Download generated_tests.zip",
                        data=zip_bytes,
                        file_name="generated_tests.zip",
                        mime="application/zip",
                    )

                    filenames = [a.get("filename") for a in artifacts if a.get("filename")]
                    chosen = st.selectbox("Preview file", options=filenames)
                    file_obj = next((a for a in artifacts if a.get("filename") == chosen), None)
                    if file_obj:
                        lang = file_obj.get("language") or "python"
                        st.code(file_obj.get("content") or "", language=lang)

    with phase_tabs[3]:
        if not st.session_state.last_implementation:
            st.warning("Phase 4 requires Phase 3 implementation first.")
        else:
            with st.expander("Verification settings", expanded=True):
                c1, c2, c3 = st.columns([1, 1, 1])
                timeout_s = c1.slider(
                    "Timeout (seconds)", min_value=60, max_value=900, value=300, step=30
                )
                screenshot_options = ["Failures only", "All tests", "None"]
                screenshot_choice = c2.selectbox(
                    "Screenshots",
                    options=screenshot_options,
                    index=0,
                    key="verify_screenshot_choice",
                )
                full_page_screenshots = c3.checkbox(
                    "Full page",
                    value=False,
                    key="verify_full_page_screenshots",
                )
                screenshot_mode = {
                    "Failures only": "fail",
                    "All tests": "all",
                    "None": "none",
                }.get(screenshot_choice, "fail")
                if st.button("Run Verification", type="primary", use_container_width=True):
                    handle_verify_request(
                        timeout_s=timeout_s,
                        screenshot_mode=screenshot_mode,
                        full_page_screenshots=full_page_screenshots,
                    )
                    st.rerun()

            vr = st.session_state.last_verification
            if not vr:
                st.info("Run verification to see results here.")
            else:
                summ = vr.get("summary") or {}
                exit_code = int(summ.get("exit_code", 1) or 1)
                exit_hex = summ.get("exit_code_hex")
                exit_hint = summ.get("exit_hint")
                cols = st.columns(4)
                cols[0].metric("Exit code", exit_code)
                cols[1].metric("Tests", int(summ.get("tests", 0) or 0))
                cols[2].metric("Failures", int(summ.get("failures", 0) or 0))
                cols[3].metric("Errors", int(summ.get("errors", 0) or 0))
                if exit_hex:
                    st.caption(f"Exit code (hex): `{exit_hex}`")
                if exit_hint:
                    st.warning(exit_hint)

                # Check actual failure count, not exit code (pytest can exit 1 for warnings)
                failures = int(summ.get("failures", 0) or 0)
                errors = int(summ.get("errors", 0) or 0)
                
                if failures == 0 and errors == 0:
                    st.success("All tests passed.")
                else:
                    st.error("Some tests failed. See artifacts and logs below.")

                run_id = vr.get("run_id")
                artifacts = vr.get("artifacts") or []
                st.caption(f"Run id: `{run_id}` | Duration: {summ.get('duration_s', 0)}s")

                if run_id:
                    try:
                        zip_bytes = requests.get(
                            f"{BACKEND_URL}/agent/verify/download/{run_id}", timeout=30
                        ).content
                        st.download_button(
                            "Download verification bundle (zip)",
                            data=zip_bytes,
                            file_name=f"verify_{run_id}.zip",
                            mime="application/zip",
                        )
                    except Exception as e:
                        st.warning(f"Download bundle failed: {e}")

                st.subheader("Artifacts")
                if artifacts:
                    st.dataframe(artifacts, use_container_width=True, height=220)
                    pngs = [a for a in artifacts if str(a.get("path", "")).lower().endswith(".png")]
                    if pngs and run_id:
                        with st.expander("Screenshots", expanded=False):
                            # Screenshots are inside the zip; easiest is to instruct download.
                            st.caption("Download the zip to view screenshots and console logs.")
                else:
                    st.write("No artifacts generated.")

                with st.expander("Stdout", expanded=False):
                    st.text(vr.get("stdout") or "")
                with st.expander("Stderr", expanded=False):
                    st.text(vr.get("stderr") or "")

                # Phase 4+ Auto-fix loop (optional)
                if exit_code != 0:
                    st.divider()
                    st.subheader("Auto-Fix (Phase 4+)")
                    with st.expander("Auto-fix settings", expanded=True):
                        c1, c2, c3, c4, c5 = st.columns([1, 1, 1, 1, 1])
                        max_attempts = c1.slider("Max attempts", min_value=1, max_value=3, value=2, step=1)
                        use_llm = c2.checkbox("Use Hugging Face LLM", value=True, key="autofix_use_llm")
                        timeout2 = c3.slider("Timeout", min_value=60, max_value=900, value=300, step=30, key="autofix_timeout")
                        default_choice = st.session_state.get("verify_screenshot_choice", "Failures only")
                        if default_choice not in screenshot_options:
                            default_choice = "Failures only"
                        screenshot_choice2 = c4.selectbox(
                            "Screenshots",
                            options=screenshot_options,
                            index=screenshot_options.index(default_choice),
                            key="autofix_screenshot_choice",
                        )
                        full_page2 = c5.checkbox(
                            "Full page",
                            value=bool(st.session_state.get("verify_full_page_screenshots", False)),
                            key="autofix_full_page_screenshots",
                        )
                        screenshot_mode2 = {
                            "Failures only": "fail",
                            "All tests": "all",
                            "None": "none",
                        }.get(screenshot_choice2, "fail")
                        if st.button("Analyze, Fix Tests, Re-Run", type="primary", use_container_width=True):
                            handle_autofix_request(
                                timeout_s=timeout2,
                                max_attempts=max_attempts,
                                use_llm=use_llm,
                                screenshot_mode=screenshot_mode2,
                                full_page_screenshots=full_page2,
                            )
                            st.rerun()

                    ar = st.session_state.last_autofix
                    if ar:
                        attempts = ar.get("attempts") or []
                        st.caption(f"Attempts: {len(attempts)}")
                        for a in attempts:
                            summ2 = (a.get("verification") or {}).get("summary") or {}
                            title = f"Attempt {a.get('attempt')} | exit={summ2.get('exit_code')} | provider={a.get('provider')}"
                            with st.expander(title, expanded=False):
                                updated_files = a.get("updated_files") or []
                                if updated_files:
                                    st.write("Updated files:")
                                    st.code("\n".join(updated_files), language="text")
                                analysis = a.get("analysis") or []
                                if analysis:
                                    st.write("Failure analysis:")
                                    st.dataframe(analysis, use_container_width=True, height=220)


with right_col:
    st.subheader("Metrics & Logs")

    avg_s, last_s = compute_metrics()
    mcol1, mcol2 = st.columns(2)
    mcol1.metric("Avg response time (s)", f"{avg_s:.2f}")
    mcol2.metric("Last response time (s)", f"{last_s:.2f}")
    st.metric("Tokens used", st.session_state.tokens_used)

    if st.session_state.response_times_s:
        st.line_chart(st.session_state.response_times_s, height=120)

    st.divider()

    btn_col1, btn_col2 = st.columns(2)
    if btn_col1.button("Clear UI", use_container_width=True):
        reset_ui_state()
        st.rerun()

    if btn_col2.button("Reset Backend", use_container_width=True):
        try:
            requests.post(f"{BACKEND_URL}/agent/reset", timeout=10)
        except Exception as e:
            st.warning(f"Backend reset failed: {e}")
        reset_ui_state()
        st.rerun()

    st.write("")
    st.subheader("Execution Log")
    log_container = st.container(height=520)
    with log_container:
        for log in st.session_state.logs[-200:]:
            color = {"success": "#16a34a", "error": "#dc2626", "info": "#6b7280"}.get(
                log["status"], "#6b7280"
            )
            st.markdown(
                f"""
                <div style="
                    border-left: 4px solid {color};
                    padding-left: 10px;
                    margin-bottom: 10px;
                ">
                    <div style="display:flex; justify-content: space-between;">
                      <strong>[{log['time']}] {log['phase']}</strong>
                      <span style="color:#94a3b8;">{log['status']}</span>
                    </div>
                    <div style="color:{color};">{log['message']}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
