"""Camera read and onboarding endpoints."""

from fastapi import APIRouter, Depends, Query

from app.core.auth import Principal, require_scope
from app.core.dependencies import get_camera_service
from app.core.exceptions import ApplicationError
from app.schemas.camera import (
    CameraDiscoveryRequest,
    CameraRegisterRequest,
    CameraResponse,
    CameraUpdateRequest,
    CameraValidateRequest,
    CameraValidationResponse,
    DiscoveredCameraResponse,
)
from app.services.camera_service import CameraService

router = APIRouter(prefix="/cameras", tags=["cameras"])


@router.get("", response_model=list[CameraResponse], summary="List cameras")
async def list_cameras(
    enabled: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    principal: Principal = Depends(require_scope("read")),
    service: CameraService = Depends(get_camera_service),
) -> list[CameraResponse]:
    return await service.list(
        enabled=enabled,
        property_ids=principal.property_ids,
        limit=page_size,
        offset=(page - 1) * page_size,
    )


@router.get("/{camera_id}", response_model=CameraResponse, summary="Get a camera")
async def get_camera(
    camera_id: int,
    principal: Principal = Depends(require_scope("read")),
    service: CameraService = Depends(get_camera_service),
) -> CameraResponse:
    return await service.get(camera_id, property_ids=principal.property_ids)


@router.post("/discover", response_model=list[DiscoveredCameraResponse], summary="Discover ONVIF cameras")
async def discover_cameras(
    body: CameraDiscoveryRequest,
    principal: Principal = Depends(require_scope("write")),
    service: CameraService = Depends(get_camera_service),
) -> list[DiscoveredCameraResponse]:
    _ = principal
    return await service.discover_cameras(body)


@router.post("/validate", response_model=CameraValidationResponse, summary="Validate an RTSP camera stream")
async def validate_camera(
    body: CameraValidateRequest,
    principal: Principal = Depends(require_scope("write")),
    service: CameraService = Depends(get_camera_service),
) -> CameraValidationResponse:
    _ = principal
    return await service.validate_stream(body)


@router.post("", response_model=CameraResponse, status_code=201, summary="Register a camera")
async def register_camera(
    body: CameraRegisterRequest,
    principal: Principal = Depends(require_scope("write")),
    service: CameraService = Depends(get_camera_service),
) -> CameraResponse:
    if principal.property_ids is not None and body.property_id not in principal.property_ids:
        raise ApplicationError("FORBIDDEN", "You cannot register cameras on this property.", 403)
    return await service.register_camera(body)


@router.patch("/{camera_id}", response_model=CameraResponse, summary="Update a camera")
async def update_camera(
    camera_id: int,
    body: CameraUpdateRequest,
    principal: Principal = Depends(require_scope("write")),
    service: CameraService = Depends(get_camera_service),
) -> CameraResponse:
    return await service.update_camera(camera_id, body, property_ids=principal.property_ids)
