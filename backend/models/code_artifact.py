from __future__ import annotations

from datetime import datetime, timezone
from typing import List

from pydantic import BaseModel, Field


class CodeArtifact(BaseModel):
    filename: str
    content: str
    language: str = "python"


class ImplementationResult(BaseModel):
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    artifacts: List[CodeArtifact] = Field(default_factory=list)
    entrypoint: str | None = None
    notes: List[str] = Field(default_factory=list)

