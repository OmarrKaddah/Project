from __future__ import annotations

"""
Phase 4: Verification runner.

Responsibilities:
- Take the generated Phase 3 code artifacts (pytest + Playwright tests)
- Write them into an isolated run directory
- Execute pytest and collect evidence the user can trust (stdout/stderr, JUnit XML,
  screenshots + console logs on failure)
- Bundle results as a zip for download in the UI
"""

import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path
from typing import Iterable
from xml.etree import ElementTree as ET

from backend.models.code_artifact import CodeArtifact
from backend.models.verification import RunArtifact, VerificationResult, VerificationSummary

DEFAULT_RUNS_DIR_NAME = "web_testing_agent_runs"
DEFAULT_VERIFY_TIMEOUT_S = 300


def get_runs_dir(*, workspace_root: Path) -> Path:
    """
    Use a directory that won't trigger `uvicorn --reload` restarts.
    Configurable via AGENT_RUNS_DIR.

    Note: We intentionally prefer a temp directory instead of the repo workspace so that
    writing files during verification doesn't cause reload loops.
    """
    configured = os.environ.get("AGENT_RUNS_DIR")
    if configured:
        return Path(configured).expanduser().resolve()

    return (Path(tempfile.gettempdir()) / DEFAULT_RUNS_DIR_NAME).resolve()


def run_verification(
    *,
    artifacts: list[CodeArtifact],
    workspace_root: Path,
    timeout_s: int = DEFAULT_VERIFY_TIMEOUT_S,
    screenshot_mode: str = "fail",
    full_page_screenshots: bool = False,
) -> VerificationResult:
    """
    Execute pytest for the provided artifacts and return a structured summary + evidence.

    This is called by Phase 4. It always writes a per-run `runner.log` to help debug
    issues that happen before pytest can even collect tests.
    """
    _ensure_module_available(
        "pytest", help_text="Install dependencies: `pip install -r requirements.txt`"
    )

    run_id = uuid.uuid4().hex[:10]
    runs_dir = get_runs_dir(workspace_root=workspace_root)
    run_dir = runs_dir / run_id
    workdir = run_dir / "workdir"
    outdir = run_dir / "artifacts"
    run_dir.mkdir(parents=True, exist_ok=True)
    workdir.mkdir(parents=True, exist_ok=True)
    outdir.mkdir(parents=True, exist_ok=True)

    _write_artifacts(workdir, artifacts)
    _write_phase4_plugin(workdir, outdir)

    junit_xml = outdir / "junit.xml"
    runner_log = outdir / "runner.log"
    started = time.time()

    env = os.environ.copy()
    # The plugin reads this directory and drops screenshots/logs into it.
    env["PHASE4_ARTIFACTS_DIR"] = str(outdir)
    # Screenshot policy: "none" | "fail" | "all"
    env["PHASE4_SCREENSHOT_MODE"] = str(screenshot_mode)
    env["PHASE4_SCREENSHOT_FULL_PAGE"] = "1" if full_page_screenshots else "0"
    env["PYTHONUTF8"] = "1"

    # We run pytest as a subprocess to avoid mixing its execution with the FastAPI server process.
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "_phase4_plugin",
        f"--junitxml={str(junit_xml)}",
    ]

    runner_log.write_text(
        "\n".join(
            [
                f"python={sys.executable}",
                f"cwd={workdir}",
                f"cmd={' '.join(cmd)}",
                f"timeout_s={timeout_s}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    proc = subprocess.run(
        cmd,
        cwd=str(workdir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        # On Windows, create an isolated process group to reduce Ctrl+C propagation from the server process.
        creationflags=_creationflags(),
        timeout=timeout_s,
    )

    duration_s = time.time() - started
    stdout = _truncate(proc.stdout or "")
    stderr = _truncate(proc.stderr or "")

    stderr = _add_hints(stderr)

    summary = _summary_from_process(exit_code=proc.returncode, duration_s=duration_s)
    if junit_xml.exists():
        summary = _summary_from_junit(junit_xml, exit_code=proc.returncode, duration_s=duration_s)

    runner_log.write_text(
        runner_log.read_text(encoding="utf-8")
        + "\n".join(
            [
                f"exit_code={proc.returncode}",
                f"duration_s={round(duration_s, 3)}",
                "",
                "=== stdout (truncated) ===",
                stdout,
                "",
                "=== stderr (truncated) ===",
                stderr,
                "",
            ]
        ),
        encoding="utf-8",
    )

    # Bundle artifacts (and junit) for download
    zip_path = run_dir / "results.zip"
    _make_zip(zip_path, [outdir, junit_xml if junit_xml.exists() else None])

    result = VerificationResult(
        run_id=run_id,
        workdir=str(workdir),
        junit_xml=str(junit_xml) if junit_xml.exists() else None,
        stdout=stdout,
        stderr=stderr,
        summary=summary,
        artifacts=_list_artifacts(outdir),
        zip_path=str(zip_path) if zip_path.exists() else None,
    )

    return result


def _ensure_module_available(module: str, *, help_text: str) -> None:
    """Fail early with a friendly message if a required dependency isn't installed."""
    check = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        capture_output=True,
        text=True,
    )
    if check.returncode != 0:
        raise RuntimeError(f"Missing required module '{module}'. {help_text}")


def _creationflags() -> int:
    """Windows-only: run subprocess in a new process group to isolate signals."""
    if os.name != "nt":
        return 0
    return int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _add_hints(stderr: str) -> str:
    """Append actionable setup hints for common environment problems."""
    s = stderr
    if "No module named pytest" in s:
        s += "\nHint: `pip install -r requirements.txt`\n"
    if "Executable doesn't exist" in s or "playwright install" in s:
        s += "\nHint: install browsers with `playwright install`\n"
    return s


def _summary_from_process(*, exit_code: int, duration_s: float) -> VerificationSummary:
    """Fallback summary when JUnit output is missing or unreadable."""
    hint = _exit_hint(exit_code)
    hex_code = f"0x{exit_code & 0xFFFFFFFF:08X}" if exit_code < 0 else None
    return VerificationSummary(
        exit_code=exit_code,
        exit_code_hex=hex_code,
        exit_hint=hint,
        duration_s=round(duration_s, 3),
        tests=0,
        failures=0,
        errors=0,
        skipped=0,
    )


def _exit_hint(exit_code: int) -> str | None:
    """Map common Windows process exit codes to readable explanations."""
    win = exit_code & 0xFFFFFFFF
    if win == 0xC000013A:
        return "Process terminated by Ctrl+C / console interrupt (Windows STATUS_CONTROL_C_EXIT)."
    if win == 0xC0000135:
        return "Missing DLL/dependency (Windows STATUS_DLL_NOT_FOUND)."
    if win == 0xC0000005:
        return "Access violation (Windows STATUS_ACCESS_VIOLATION)."
    return None


def _safe_relpath(path: str) -> str:
    """Normalize artifact filenames to safe relative paths (zip/write friendly)."""
    path = path.replace("\\", "/")
    path = re.sub(r"^/+", "", path)
    path = path.replace("..", "_")
    return path


def _write_artifacts(workdir: Path, artifacts: Iterable[CodeArtifact]) -> None:
    """
    Materialize code artifacts to disk so pytest can collect them.

    Also inject a default `tests/conftest.py` if the LLM forgot to define the Playwright
    `page` fixture (common failure mode).
    """
    wrote_conftest = False
    for a in artifacts:
        rel = _safe_relpath(a.filename)
        dest = workdir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(a.content, encoding="utf-8")
        if rel.replace("\\", "/") == "tests/conftest.py":
            wrote_conftest = True

    conftest_path = workdir / "tests" / "conftest.py"
    if not wrote_conftest and not conftest_path.exists():
        conftest_path.parent.mkdir(parents=True, exist_ok=True)
        conftest_path.write_text(_default_conftest(), encoding="utf-8")


def _default_conftest() -> str:
    """Minimal Playwright `page` fixture for pytest-based tests."""
    return "\n".join(
        [
            "import pytest",
            "from playwright.sync_api import sync_playwright",
            "",
            "@pytest.fixture()",
            "def page():",
            "    with sync_playwright() as p:",
            "        browser = p.chromium.launch(headless=True)",
            "        context = browser.new_context()",
            "        page = context.new_page()",
            "        yield page",
            "        context.close()",
            "        browser.close()",
            "",
        ]
    )


def _write_phase4_plugin(workdir: Path, outdir: Path) -> None:
    """
    Write a local pytest plugin used during verification.

    It collects:
    - console logs (always, when a `page` fixture is present)
    - screenshots on failures
    """
    plugin = f"""
import os
from pathlib import Path

import pytest

ARTIFACTS_DIR = Path(os.environ.get("PHASE4_ARTIFACTS_DIR", {repr(str(outdir))}))
ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

SCREENSHOT_MODE = os.environ.get("PHASE4_SCREENSHOT_MODE", "fail").strip().lower()
FULL_PAGE = os.environ.get("PHASE4_SCREENSHOT_FULL_PAGE", "0") in ("1", "true", "yes")

def _safe_name(nodeid: str) -> str:
    return "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in nodeid)[:180]

def _should_screenshot(rep) -> bool:
    if SCREENSHOT_MODE == "none":
        return False
    if SCREENSHOT_MODE == "all":
        return True
    # default: only failures
    return bool(rep.failed)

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
        (ARTIFACTS_DIR / f"{{name}}.console.log").write_text("\\n".join(logs), encoding="utf-8")

    if page is not None and _should_screenshot(rep):
        try:
            page.screenshot(path=str(ARTIFACTS_DIR / f"{{name}}.png"), full_page=FULL_PAGE)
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
        page.on("console", lambda msg: logs.append(f"[console][{{msg.type}}] {{msg.text}}"))
        page.on("pageerror", lambda err: logs.append(f"[pageerror] {{err}}"))
    except Exception:
        return
"""
    (workdir / "_phase4_plugin.py").write_text(plugin.strip() + "\n", encoding="utf-8")


def _list_artifacts(outdir: Path) -> list[RunArtifact]:
    """Enumerate evidence artifacts created during verification for UI display."""
    items: list[RunArtifact] = []
    if not outdir.exists():
        return items
    for p in outdir.rglob("*"):
        if p.is_file():
            kind = p.suffix.lstrip(".").lower() or "file"
            items.append(
                RunArtifact(
                    path=str(p.relative_to(outdir)).replace("\\", "/"),
                    kind=kind,
                    size_bytes=p.stat().st_size,
                )
            )
    items.sort(key=lambda x: x.path)
    return items


def _make_zip(zip_path: Path, sources: list[Path | None]) -> None:
    """Bundle evidence into a single zip for download."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src in sources:
            if src is None or not src.exists():
                continue
            if src.is_file():
                zf.write(src, arcname=src.name)
            else:
                for p in src.rglob("*"):
                    if p.is_file():
                        zf.write(p, arcname=str(Path(src.name) / p.relative_to(src)))


def _truncate(s: str, limit: int = 20000) -> str:
    """Keep logs bounded so API responses stay small and snappy."""
    s = s.replace("\r\n", "\n")
    if len(s) <= limit:
        return s
    return s[:limit] + "\n... (truncated)\n"


def _summary_from_junit(junit_xml: Path, *, exit_code: int, duration_s: float) -> VerificationSummary:
    """Parse JUnit XML to extract tests/failures/errors/skips."""
    try:
        tree = ET.parse(junit_xml)
        root = tree.getroot()

        tests, failures, errors, skipped = _junit_totals(root)
        return VerificationSummary(
            exit_code=exit_code,
            exit_code_hex=f"0x{exit_code & 0xFFFFFFFF:08X}" if exit_code < 0 else None,
            exit_hint=_exit_hint(exit_code),
            duration_s=round(duration_s, 3),
            tests=tests,
            failures=failures,
            errors=errors,
            skipped=skipped,
        )
    except Exception:
        return _summary_from_process(exit_code=exit_code, duration_s=duration_s)


def _junit_totals(root: ET.Element) -> tuple[int, int, int, int]:
    """
    Supports either <testsuite> or <testsuites>.
    If totals are not present at root, sum child testsuite attributes.
    """
    if "tests" in root.attrib:
        tests = int(root.attrib.get("tests", "0") or 0)
        failures = int(root.attrib.get("failures", "0") or 0)
        errors = int(root.attrib.get("errors", "0") or 0)
        skipped = int(root.attrib.get("skipped", root.attrib.get("skip", "0") or 0) or 0)
        return tests, failures, errors, skipped

    tests = failures = errors = skipped = 0
    for ts in root.findall(".//testsuite"):
        tests += int(ts.attrib.get("tests", "0") or 0)
        failures += int(ts.attrib.get("failures", "0") or 0)
        errors += int(ts.attrib.get("errors", "0") or 0)
        skipped += int(ts.attrib.get("skipped", ts.attrib.get("skip", "0") or 0) or 0)
    return tests, failures, errors, skipped
