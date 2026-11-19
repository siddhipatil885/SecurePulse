from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.case import CaseDetail, CaseEvidence, CaseTimelineItem
from app.schemas.dispatch import OfferView


class NotificationReport(BaseModel):
    kind: str
    destination: str | None
    status: str
    attempts: int = Field(ge=0)
    last_attempt_at: datetime | None = None


class ReportLocation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    assignment_id: int
    latitude: float
    longitude: float
    accuracy_m: float | None
    heading: float | None
    speed_mps: float | None
    recorded_at: datetime


class IncidentReport(BaseModel):
    generated_at: datetime
    incident: CaseDetail
    timeline: list[CaseTimelineItem]
    evidence: list[CaseEvidence]
    assignments: list[OfferView]
    notifications: list[NotificationReport]
    metrics: dict[str, Any]
    tracking: dict[str, Any]
    location_history: list[ReportLocation] = Field(default_factory=list)
