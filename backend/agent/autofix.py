from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from backend.llm.huggingface_router import HuggingFaceRouterClient, LLMJsonError
from backend.models.autofix import FailureFinding
from backend.models.code_artifact import CodeArtifact, ImplementationResult
from backend.models.page_model import PageModel
from backend.models.test_plan import TestPlan
from backend.models.verification import VerificationResult


@dataclass(frozen=True)
class PatchMeta:
    provider: str
    model: str | None
    tokens_used: int
    llm_error: str | None = None


class PatchResponseModel(ImplementationResult):
    """
    The LLM returns an ImplementationResult-like object (artifacts + notes + entrypoint),
    but we only accept artifacts under `tests/`.
    """


def analyze_failures(verification: VerificationResult) -> list[FailureFinding]:
    """
    Convert verification outputs into a list of human-readable failure explanations.

    This is intentionally heuristic-based so it works even without LLM access.
    """
    findings: list[FailureFinding] = []

    # Prefer JUnit parsing when available; otherwise fall back to stderr.
    junit_path = Path(verification.junit_xml) if verification.junit_xml else None
    if junit_path and junit_path.exists():
        findings.extend(_findings_from_junit(junit_path))

    if not findings:
        findings.extend(_findings_from_stderr(verification.stderr))

    # As an additional fallback, try to classify from stdout when pytest is in -q mode.
    if not findings:
        findings.extend(_findings_from_stderr(verification.stdout))

    # If we still have nothing and exit != 0, emit a generic message.
    if not findings and verification.summary.exit_code != 0:
        findings.append(
            FailureFinding(
                test_id="(unknown)",
                kind="error",
                why="Pytest exited non-zero but no failure details were extracted.",
                evidence=(verification.stderr or verification.stdout or "")[:1200] or None,
                likely_test_issue=False,
            )
        )

    return findings


def patch_tests_with_llm(
    *,
    llm: HuggingFaceRouterClient,
    page_model: PageModel | None,
    test_plan: TestPlan | None,
    implementation: ImplementationResult,
    verification: VerificationResult,
    findings: list[FailureFinding],
) -> tuple[ImplementationResult, PatchMeta]:
    """
    Ask an LLM to patch the generated test suite based on failing evidence.

    Returns updated implementation artifacts (tests only). If the LLM fails, raises.
    """
    if not llm.is_configured():
        raise RuntimeError("HF_TOKEN not configured")

    failing_files = _files_likely_involved(verification, implementation)
    current_tests = _select_artifacts_for_context(implementation.artifacts, failing_files=failing_files)

    system = (
        "You are a senior QA engineer fixing Playwright+pytest tests.\n"
        "\n"
        "CRITICAL - OUTPUT FORMAT:\n"
        "- Return ONLY a valid JSON object (no markdown, no code blocks)\n"
        "- Use double quotes, no trailing commas\n"
        "- Start with { and end with }\n"
        "\n"
        "YOUR TASK:\n"
        "1. Analyze the test failures provided in the findings\n"
        "2. MODIFY the test code to fix the failures\n"
        "3. Return the CORRECTED test files under tests/\n"
        "4. Explain your changes in the 'notes' field\n"
        "\n"
        "IMPORTANT:\n"
        "- You MUST actually change the code to fix failures - do not return unchanged code\n"
        "- Add proper waits: expect(...).to_be_visible(), to_have_url(), etc.\n"
        "- Fix locators if they're wrong or brittle\n"
        "- Add skip markers with pytest.mark.skip(reason='...') if site blocks automation\n"
        "- Do NOT change the web app - only fix the tests\n"
        "- Keep changes minimal but effective\n"
        "\n"
        "JSON SCHEMA:\n"
        "{\n"
        '  "artifacts": [{"filename":"tests/...", "content":"<full fixed code>", "language":"python"}],\n'
        '  "entrypoint": "pytest -q",\n'
        '  "notes": ["Explain what you fixed and why"]\n'
        "}"
    )

    payload: dict[str, Any] = {
        "verification": {
            "summary": verification.summary.model_dump(),
            "stdout": (verification.stdout or "")[-6000:],
            "stderr": (verification.stderr or "")[-6000:],
        },
        "findings": [f.model_dump() for f in findings][:30],
        "current_tests": [{"filename": a.filename, "content": a.content} for a in current_tests],
        "page": (page_model.model_dump() if page_model else None),
        "plan": (test_plan.model_dump() if test_plan else None),
        "rules": [
            "Keep filenames under tests/ only.",
            "Always ensure tests/conftest.py exists and provides a `page` fixture.",
            "Avoid using brittle selectors; prefer get_by_role(name=...) when possible.",
            "Add waits (expect(...).to_be_visible / to_have_url) when needed.",
        ],
    }

    user = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    try:
        obj, usage = llm.chat_json(system=system, user=user, temperature=0.2, max_tokens=4000)
    except LLMJsonError as e:
        preview = (e.raw_text or "").strip().replace("\r", "")
        if len(preview) > 800:
            preview = preview[:800] + "…"
        elif not preview:
            preview = "(empty response)"
        raise RuntimeError(f"LLM returned invalid JSON.\n\nRaw output preview:\n{preview}") from e

    patched = PatchResponseModel.model_validate(obj)

    patched.artifacts = [
        a for a in patched.artifacts if a.filename.replace("\\", "/").startswith("tests/")
    ]
    if not patched.artifacts:
        raise ValueError(
            f"LLM did not return any test artifacts under tests/. "
            f"Response had {len(obj.get('artifacts', []))} total artifacts. "
            f"Notes: {patched.notes[:200] if patched.notes else 'none'}"
        )

    merged = _merge_artifacts(implementation, patched.artifacts)
    return merged, PatchMeta(provider="huggingface_router", model=llm.model, tokens_used=usage.total_tokens)


def _merge_artifacts(base: ImplementationResult, updates: list[CodeArtifact]) -> ImplementationResult:
    """
    Replace/insert updated files while keeping non-test artifacts unchanged.
    """
    updates_by_name = {u.filename.replace("\\", "/"): u for u in updates}

    merged: list[CodeArtifact] = []
    seen: set[str] = set()

    for a in base.artifacts:
        name = a.filename.replace("\\", "/")
        if name in updates_by_name:
            merged.append(updates_by_name[name])
            seen.add(name)
        else:
            merged.append(a)
            seen.add(name)

    for name, art in updates_by_name.items():
        if name not in seen:
            merged.append(art)

    return ImplementationResult(
        created_at=base.created_at,
        artifacts=merged,
        entrypoint=base.entrypoint,
        notes=base.notes,
    )


def _files_likely_involved(verification: VerificationResult, implementation: ImplementationResult) -> set[str]:
    """
    Extract likely failing filenames from stderr / junit content and match them to artifacts.
    """
    text = (verification.stderr or "") + "\n" + (verification.stdout or "")
    candidates: set[str] = set()
    for m in re.finditer(r"(tests[/\\\\][^:\\s]+\\.py)", text):
        candidates.add(m.group(1).replace("\\", "/"))

    # If nothing extracted, fall back to all tests.
    if not candidates:
        for a in implementation.artifacts:
            name = a.filename.replace("\\", "/")
            if name.startswith("tests/") and name.endswith(".py"):
                candidates.add(name)
    return candidates


def _select_artifacts_for_context(artifacts: list[CodeArtifact], *, failing_files: set[str]) -> list[CodeArtifact]:
    """
    Choose a small subset of artifacts to send to the LLM.
    """
    selected: list[CodeArtifact] = []
    for a in artifacts:
        name = a.filename.replace("\\", "/")
        if name == "tests/conftest.py":
            selected.append(a)
    for a in artifacts:
        name = a.filename.replace("\\", "/")
        if name in failing_files and name != "tests/conftest.py":
            selected.append(a)
    # Keep payload bounded
    return selected[:8]


def _findings_from_stderr(stderr: str) -> list[FailureFinding]:
    """
    Basic pytest stderr parsing for common errors (collection, missing fixture, timeouts).
    """
    if not stderr:
        return []

    if "fixture 'page' not found" in stderr:
        return [
            FailureFinding(
                test_id="(collection)",
                kind="collection_error",
                why="Tests request a `page` fixture but no pytest fixture named `page` exists.",
                evidence=_extract_block(stderr, "fixture 'page' not found", max_chars=1200),
                likely_test_issue=True,
                suggested_fix="Ensure `tests/conftest.py` defines a `page` fixture using sync_playwright().",
            )
        ]

    if "No module named pytest" in stderr:
        return [
            FailureFinding(
                test_id="(env)",
                kind="env_error",
                why="Pytest is not installed in the runtime environment.",
                evidence=_extract_block(stderr, "No module named pytest", max_chars=800),
                likely_test_issue=False,
                suggested_fix="Run `pip install -r requirements.txt`.",
            )
        ]

    # Generic fallback: treat as test error.
    return [
        FailureFinding(
            test_id="(unknown)",
            kind="error",
            why="Pytest reported an error; see stderr for details.",
            evidence=stderr[-1200:],
            likely_test_issue=True,
        )
    ]


def _findings_from_junit(junit_xml: Path) -> list[FailureFinding]:
    """
    Parse junit.xml and return findings for failures/errors per testcase.
    """
    findings: list[FailureFinding] = []
    try:
        root = ET.parse(junit_xml).getroot()
    except Exception:
        return findings

    # Some JUnit producers include XML namespaces, which makes simple XPath queries miss nodes.
    for tc in _iter_by_localname(root, "testcase"):
        test_id = _test_id_from_testcase(tc)
        failure = _find_child_by_localname(tc, "failure")
        error = _find_child_by_localname(tc, "error")
        node = failure or error
        if node is None:
            continue

        kind = "failure" if node is failure else "error"
        message = (node.attrib.get("message") or "").strip()
        text = (node.text or "").strip()
        evidence = "\n".join([p for p in [message, text] if p])[:4000] or None

        why, likely_test_issue, suggestion = _classify_failure(evidence or "")
        findings.append(
            FailureFinding(
                test_id=test_id,
                kind=kind,
                why=why,
                evidence=evidence,
                likely_test_issue=likely_test_issue,
                suggested_fix=suggestion,
            )
        )

    return findings


def _localname(tag: str) -> str:
    # Namespace-aware localname extraction: "{ns}testcase" -> "testcase"
    return tag.rsplit("}", 1)[-1]


def _iter_by_localname(root: ET.Element, name: str):
    for node in root.iter():
        if _localname(node.tag) == name:
            yield node


def _find_child_by_localname(parent: ET.Element, name: str) -> ET.Element | None:
    for child in list(parent):
        if _localname(child.tag) == name:
            return child
    return None


def _test_id_from_testcase(tc: ET.Element) -> str:
    name = (tc.attrib.get("name") or "").strip()
    cls = (tc.attrib.get("classname") or "").strip()
    if cls and name:
        return f"{cls}::{name}"
    return name or cls or "(unknown)"


def _classify_failure(evidence: str) -> tuple[str, bool, str | None]:
    """
    Heuristic classification:
    - If it's a locator/timeout/navigation issue, likely tests need to be more robust.
    - If it's an assertion mismatch, it could be test or app; we default to test-side explanation.
    """
    e = evidence.lower()

    if "timeout" in e or "timed out" in e:
        return (
            "Playwright timed out waiting for an element/state; likely the test needs better waits or a more stable locator.",
            True,
            "Use `expect(locator).to_be_visible()` / `to_have_url()` and prefer stable locators (data-testid/get_by_role).",
        )
    if "strict mode violation" in e:
        return (
            "Locator matched multiple elements (Playwright strict mode). The selector is too broad.",
            True,
            "Refine the locator (get_by_role(name=...), add exact text, or narrow with css/xpath).",
        )
    if "not found" in e or "waiting for selector" in e or "no node found" in e:
        return (
            "Element could not be found using the current locator; the page structure likely differs from what the test expects.",
            True,
            "Update locator strategy (prefer get_by_role/get_by_label/test ids) and add minimal waits after navigation.",
        )
    if "assert" in e:
        return (
            "An assertion failed; the test's expected behavior did not match what happened at runtime.",
            True,
            "Re-check the expected behavior; update assertions to match the actual UI state or add waits before asserting.",
        )
    if "captcha" in e or "unusual traffic" in e:
        return (
            "The target site appears to block automation (captcha/unusual traffic). Tests may not be reliably verifiable.",
            False,
            "Consider switching target URL/app, or mark tests as skipped when captcha is detected.",
        )

    return (
        "Test failed with an unexpected error; see evidence for details.",
        True,
        "Inspect the traceback and adjust locators/waits or assertions accordingly.",
    )


def _extract_block(text: str, needle: str, *, max_chars: int) -> str:
    idx = text.find(needle)
    if idx == -1:
        return text[:max_chars]
    start = max(0, idx - 300)
    end = min(len(text), idx + max_chars)
    return text[start:end]
