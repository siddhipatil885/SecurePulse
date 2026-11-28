from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime


class PropertyAccess(BaseModel):
    id: int
    name: str
    role: Literal["owner", "reporter"]


class ReporterProfile(BaseModel):
    id: int
    email: str
    name: str
    properties: list[PropertyAccess]


class ReporterCamera(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    location: str | None
    enabled: bool
    property_id: int
    connection_status: Literal["online", "offline", "disabled", "unknown"] = "unknown"
    status_observed_at: datetime | None = None


class ReporterEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    camera_id: int
    event_type: str
    object_type: str
    confidence: float
    timestamp: datetime
    severity: str
    status: str
    reason: str | None
    zone: str | None
    property_id: int
    camera_name: str | None = None
    property_name: str | None = None
    has_snapshot: bool = False
    has_clip: bool = False
    can_verify: bool = False
    verified_at: datetime | None = None
    verified_by: str | None = None


class FalseAlarmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: UUID
    reason: str = Field(default="Owner marked this detection as a false alarm", min_length=3, max_length=1000)


class IncidentReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: UUID
    event_id: int | None = Field(default=None, ge=1)
    camera_id: int = Field(ge=1)
    category: Literal["intrusion", "suspicious_activity", "fire", "medical", "other"]
    description: str = Field(min_length=10, max_length=2000)
    location: str = Field(min_length=3, max_length=500)
    confirmed: Literal[True]


class IncidentReportResponse(BaseModel):
    incident_id: int
    status: str
    confirmed_at: datetime
    dispatch_status: Literal["not_dispatched"] = "not_dispatched"


class ReporterEventPage(BaseModel):
    items: list[ReporterEvent]
    page: int
    page_size: int
    total: int


class ReporterSummary(BaseModel):
    camera_count: int
    event_count: int
    active_alert_count: int
    connected_camera_count: int | None = None
    active_incident_count: int | None = None
    security_status: Literal["unknown"] = "unknown"
