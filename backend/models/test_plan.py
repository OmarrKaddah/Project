from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List

from pydantic import BaseModel, Field


class TestStep(BaseModel):
    action: str
    element_id: str | None = None
    locator_hint: str | None = None
    value: str | None = None
    assertion: str | None = None
    note: str | None = None


class TestCase(BaseModel):
    id: str
    title: str
    description: str | None = None
    priority: int = 3
    enabled: bool = True
    steps: List[TestStep] = Field(default_factory=list)
    covered_element_ids: List[str] = Field(default_factory=list)
    tags: List[str] = Field(default_factory=list)


class CoverageSummary(BaseModel):
    total_elements: int
    covered_elements: int
    coverage_pct: float
    uncovered_element_ids: List[str] = Field(default_factory=list)
    covered_by_role: Dict[str, int] = Field(default_factory=dict)


class TestPlan(BaseModel):
    url: str | None = None
    title: str | None = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    cases: List[TestCase] = Field(default_factory=list)
    coverage: CoverageSummary | None = None

