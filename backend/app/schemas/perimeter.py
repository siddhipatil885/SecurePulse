"""Property-scoped normalized perimeter configuration for a demo camera."""

from datetime import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.security.zones.geometry import is_valid_polygon
from app.security.models import Point


class NormalizedPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: float = Field(ge=0, le=1, allow_inf_nan=False)
    y: float = Field(ge=0, le=1, allow_inf_nan=False)


class RestrictedWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weekdays: list[int] = Field(default_factory=lambda: list(range(7)), min_length=1)
    start: time
    end: time

    @model_validator(mode="after")
    def validate_window(self):
        if any(day < 0 or day > 6 for day in self.weekdays) or self.start == self.end:
            raise ValueError("Use weekdays 0-6 and different start/end times")
        if self.start.tzinfo is not None or self.end.tzinfo is not None:
            raise ValueError("Window times must be local and timezone-naive")
        return self


class PerimeterZone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(min_length=1, max_length=120, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=120)
    polygon: list[NormalizedPoint] = Field(min_length=3, max_length=32)
    active: bool = True
    sensitivity: int = Field(default=3, ge=1, le=5)
    high_security: bool = False
    minimum_confidence: float = Field(default=0.5, ge=0, le=1)
    minimum_dwell_seconds: float = Field(default=0, ge=0, le=3600)
    repeated_approach_threshold: int = Field(default=3, ge=2, le=20)
    repeated_approach_window_seconds: float = Field(default=600, ge=30, le=3600)
    restricted_hours: list[RestrictedWindow] = Field(default_factory=list, max_length=14)
    timezone: str = Field(default="Asia/Kolkata", min_length=1, max_length=64)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("Use a valid IANA timezone") from error
        return value

    @model_validator(mode="after")
    def validate_geometry(self):
        points = [Point(x=point.x, y=point.y) for point in self.polygon]
        if not is_valid_polygon(points):
            raise ValueError("Polygon must be finite, non-degenerate, and non-self-intersecting")
        return self


class PerimeterPolicyReplace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zones: list[PerimeterZone] = Field(max_length=8)

    @model_validator(mode="after")
    def unique_zone_ids(self):
        ids = [zone.external_id for zone in self.zones]
        if len(ids) != len(set(ids)):
            raise ValueError("Perimeter zone IDs must be unique")
        return self


class PerimeterZoneResponse(PerimeterZone):
    id: int


class PerimeterPolicyResponse(BaseModel):
    camera_id: int
    property_id: int
    zones: list[PerimeterZoneResponse]
