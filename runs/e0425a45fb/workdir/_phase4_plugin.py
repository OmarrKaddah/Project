import os
from pathlib import Path

import pytest

ARTIFACTS_DIR = Path(os.environ.get("PHASE4_ARTIFACTS_DIR", 'C:\\university\\Fall 2025\\Generative AI\\genproject\\runs\\e0425a45fb\\artifacts'))
ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

def _safe_name(nodeid: str) -> str:
    return "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in nodeid)[:180]

@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when != "call":
        return

    page = None
    try:
        page = item.funcargs.get("page")
    except Exception:
        page = None

    name = _safe_name(item.nodeid)

    # Always write a per-test console log, if collected
    logs = getattr(item, "_phase4_console", None) or []
    if logs:
        (ARTIFACTS_DIR / f"{name}.console.log").write_text("\n".join(logs), encoding="utf-8")

    if rep.failed and page is not None:
        try:
            page.screenshot(path=str(ARTIFACTS_DIR / f"{name}.png"), full_page=True)
        except Exception:
            pass

@pytest.hookimpl(tryfirst=True)
def pytest_runtest_call(item):
    try:
        page = item.funcargs.get("page")
    except Exception:
        return
    logs = []
    item._phase4_console = logs
    try:
        page.on("console", lambda msg: logs.append(f"[console][{msg.type}] {msg.text}"))
        page.on("pageerror", lambda err: logs.append(f"[pageerror] {err}"))
    except Exception:
        return
