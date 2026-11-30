"""Camera API and onboarding schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CameraHealthSnapshot(BaseModel):
    camera_id: int
    frigate_camera_name: str
    connection_state: str
    stream_available: bool
    camera_fps: float | None = None
    process_fps: float | None = None
    detection_fps: float | None = None
    detection_enabled: bool | None = None
    last_successful_frame_at: datetime | None = None
    reconnection_attempts: int = 0
    last_detection_at: datetime | None = None
    decoding_errors: int = 0
    observed_at: datetime | None = None


class CameraResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    property_id: int
    name: str
    frigate_camera_name: str
    location: str | None
    enabled: bool
    connection_host: str | None = None
    rtsp_port: int | None = None
    stream_profile: str | None = None
    stream_reference: str | None = None
    discovery_protocol: str | None = None
    has_credentials: bool = False
    health_status: str | None = None
    health_observed_at: datetime | None = None
    health_details: CameraHealthSnapshot | None = None
    created_at: datetime | None
    updated_at: datetime | None


class CameraDiscoveryRequest(BaseModel):
    network_cidr: str = Field(min_length=7, max_length=64)
    timeout_seconds: float = Field(default=2.0, gt=0.2, le=10.0)


class DiscoveredStreamProfile(BaseModel):
    token: str
    name: str
    rtsp_url: str | None = None
    encoding: str | None = None
    resolution: str | None = None


class DiscoveredCameraResponse(BaseModel):
    ip_address: str
    port: int = 80
    manufacturer: str | None = None
    model: str | None = None
    protocol: Literal["onvif", "manual_rtsp"] = "onvif"
    onvif_xaddr: str | None = None
    profiles: list[DiscoveredStreamProfile] = Field(default_factory=list)


class CameraValidateRequest(BaseModel):
    rtsp_url: str = Field(min_length=8, max_length=512)
    username: str | None = Field(default=None, max_length=128)
    password: str | None = Field(default=None, max_length=256, repr=False)
    timeout_seconds: float = Field(default=5.0, gt=0.5, le=15.0)
    capture_preview: bool = True


class CameraValidationResponse(BaseModel):
    reachable: bool
    authenticated: bool
    frame_captured: bool
    sanitized_rtsp_url: str
    codec: str | None = None
    resolution: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    preview_jpeg_base64: str | None = None
    error_code: str | None = None
    message: str


class CameraRegisterRequest(BaseModel):
    property_id: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=255)
    location: str | None = Field(default=None, max_length=512)
    rtsp_url: str = Field(min_length=8, max_length=512)
    username: str | None = Field(default=None, max_length=128)
    password: str | None = Field(default=None, max_length=256, repr=False)
    stream_profile: str | None = Field(default=None, max_length=128)
    discovery_protocol: Literal["onvif", "manual_rtsp"] = "manual_rtsp"
    frigate_camera_name: str | None = Field(default=None, max_length=64)
    enabled: bool = True
    detect_width: int = Field(default=1280, ge=320, le=3840)
    detect_height: int = Field(default=720, ge=240, le=2160)
    detect_fps: int = Field(default=5, ge=1, le=30)
    apply_frigate_config: bool = True


class CameraUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    location: str | None = Field(default=None, max_length=512)
    enabled: bool | None = None


class CameraDeleteResponse(BaseModel):
    camera_id: int
    frigate_camera_name: str
    deleted: bool
    frigate_updated: bool
    message: str


class CameraReconnectResponse(BaseModel):
    camera_id: int
    frigate_camera_name: str
    reconnected: bool
    connection_state: str
    reconnection_attempts: int
    validation: CameraValidationResponse | None = None
    message: str
