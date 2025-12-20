from __future__ import annotations

from datetime import datetime, timezone
from typing import List

from pydantic import BaseModel, Field


class RunArtifact(BaseModel):
    path: str
    kind: str
    size_bytes: int


class VerificationSummary(BaseModel):
    exit_code: int
    exit_code_hex: str | None = None
    exit_hint: str | None = None
    duration_s: float
    tests: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0


class VerificationResult(BaseModel):
    run_id: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    workdir: str
    junit_xml: str | None = None
    stdout: str = ""
    stderr: str = ""
    summary: VerificationSummary
    artifacts: List[RunArtifact] = Field(default_factory=list)
    zip_path: str | None = None
