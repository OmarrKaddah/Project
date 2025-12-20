from __future__ import annotations

from datetime import datetime, timezone
from typing import List

from pydantic import BaseModel, Field

from backend.models.code_artifact import ImplementationResult
from backend.models.verification import VerificationResult


class FailureFinding(BaseModel):
    """
    Human-readable explanation of why a test failed.

    This is meant for Phase 4 UX: trust-building and collaborative debugging.
    """

    test_id: str
    kind: str  # "failure" | "error" | "collection_error" | "env_error"
    why: str
    evidence: str | None = None
    likely_test_issue: bool = True
    suggested_fix: str | None = None


class AutoFixAttempt(BaseModel):
    """
    One "analyze -> patch -> re-run" iteration.
    """

    attempt: int
    provider: str
    model: str | None = None
    tokens_used: int = 0
    analysis: List[FailureFinding] = Field(default_factory=list)
    updated_files: List[str] = Field(default_factory=list)
    verification: VerificationResult


class AutoFixResult(BaseModel):
    """
    Full auto-fix run, including the final implementation + the latest verification result.
    """

    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    attempts: List[AutoFixAttempt] = Field(default_factory=list)
    implementation: ImplementationResult
    final_verification: VerificationResult

