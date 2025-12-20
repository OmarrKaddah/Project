from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List

from pydantic import BaseModel, Field


class PageElement(BaseModel):
    element_id: str
    tag: str
    role: str | None = None
    name: str | None = None
    text: str | None = None
    attributes: Dict[str, str] = Field(default_factory=dict)
    locators: Dict[str, str] = Field(default_factory=dict)
    actions: List[str] = Field(default_factory=list)
    visible: bool | None = None
    enabled: bool | None = None


class PageModel(BaseModel):
    url: str
    title: str
    extracted_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    elements: List[PageElement]
