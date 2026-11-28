"""Explicit dispatch and responder contracts."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class MarshalCreate(BaseModel):
    user_id: int = Field(ge=1)
    property_id: int = Field(ge=1)
    service_area: str | None = Field(default=None, max_length=255)
    capacity: int = Field(default=1, ge=1, le=10)


class AvailabilityUpdate(BaseModel):
    on_duty: bool
    available: bool


class MarshalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: int
    property_id: int
    service_area: str | None
    active: bool
    capacity: int


class DispatchRequest(BaseModel):
    request_id: UUID
    reason: str = Field(min_length=1, max_length=1000)


class AssignmentCommand(DispatchRequest):
    command: Literal["accept", "reject", "en_route", "on_scene", "resolve", "cancel"]
    expected_version: int = Field(ge=1)


class AssignmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    property_id: int
    security_event_id: int
    marshal_profile_id: int
    status: str
    offered_at: datetime
    expires_at: datetime
    accepted_at: datetime | None
    closed_at: datetime | None
    version: int


class AssignmentHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    previous_status: str | None
    new_status: str
    actor_subject: str
    reason: str | None
    occurred_at: datetime


class MarshalIncidentResponse(BaseModel):
    incident_id: int
    event_type: str
    severity: str
    camera_name: str
    location: str | None
    description: str | None
    category: str | None
