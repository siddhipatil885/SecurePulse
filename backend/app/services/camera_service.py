"""Camera application service including onboarding and lifecycle management."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.exceptions import ApplicationError
from app.models.camera import Camera
from app.repositories.cameras import CameraRepository
from app.schemas.camera import (
    CameraDiscoveryRequest,
    CameraRegisterRequest,
    CameraUpdateRequest,
    CameraValidateRequest,
    CameraValidationResponse,
    DiscoveredCameraResponse,
)
from app.services.camera_credentials import (
    build_authenticated_rtsp_url,
    encrypt_camera_credentials,
    extract_embedded_credentials,
    sanitize_rtsp_url,
)
from app.services.camera_discovery import discover_onvif_cameras
from app.services.camera_validation import validate_camera_stream
from app.services.frigate_config_manager import (
    generate_frigate_camera_name,
    register_camera_in_frigate,
    rollback_camera_in_frigate,
    validate_frigate_camera_name,
)


class CameraService:
    """Coordinate camera reads and safe onboarding without exposing secrets."""

    def __init__(self, repository: CameraRepository) -> None:
        self.repository = repository

    async def list(
        self,
        enabled: bool | None = None,
        property_ids: frozenset[int] | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Camera]:
        return await self.repository.list(
            enabled=enabled, property_ids=property_ids, limit=limit, offset=offset
        )

    async def get(
        self, camera_id: int, property_ids: frozenset[int] | None = None
    ) -> Camera:
        camera = await self.repository.get_by_id(camera_id, property_ids=property_ids)
        if camera is None:
            raise ApplicationError(
                "CAMERA_NOT_FOUND", "The requested camera does not exist.", 404
            )
        return camera

    async def get_by_frigate_name(
        self, camera_name: str, property_ids: frozenset[int] | None = None
    ) -> Camera:
        camera = await self.repository.get_authorized_by_frigate_name(camera_name, property_ids)
        if camera is None:
            raise ApplicationError("CAMERA_NOT_FOUND", "The requested camera does not exist.", 404)
        return camera

    async def discover_cameras(self, body: CameraDiscoveryRequest) -> list[DiscoveredCameraResponse]:
        settings = get_settings()
        return await discover_onvif_cameras(
            body.network_cidr, settings, timeout_seconds=body.timeout_seconds
        )

    async def validate_stream(self, body: CameraValidateRequest) -> CameraValidationResponse:
        return validate_camera_stream(
            rtsp_url=body.rtsp_url,
            username=body.username,
            password=body.password,
            timeout_seconds=body.timeout_seconds,
            capture_preview=body.capture_preview,
        )

    async def register_camera(self, body: CameraRegisterRequest) -> Camera:
        settings = get_settings()
        sanitized_url, host, port, _scheme = sanitize_rtsp_url(body.rtsp_url)
        embedded_user, embedded_pass = extract_embedded_credentials(body.rtsp_url)
        username = body.username if body.username is not None else embedded_user
        password = body.password if body.password is not None else embedded_pass

        if body.frigate_camera_name:
            frigate_name = validate_frigate_camera_name(body.frigate_camera_name)
        else:
            base_name = generate_frigate_camera_name(body.name, body.property_id)
            frigate_name = base_name
            suffix = 2
            while await self.repository.get_by_frigate_name(frigate_name) is not None:
                frigate_name = f"{base_name[:44]}_{suffix}"
                suffix += 1

        if await self.repository.get_by_frigate_name(frigate_name) is not None:
            raise ApplicationError(
                "DUPLICATE_CAMERA",
                f"A camera with identifier '{frigate_name}' already exists.",
                409,
            )

        encrypted_creds = encrypt_camera_credentials(username, password, settings)
        camera = Camera(
            property_id=body.property_id,
            name=body.name.strip(),
            frigate_camera_name=frigate_name,
            location=body.location.strip() if body.location else None,
            enabled=body.enabled,
            connection_host=host,
            rtsp_port=port,
            stream_profile=body.stream_profile.strip() if body.stream_profile else None,
            stream_reference=sanitized_url,
            discovery_protocol=body.discovery_protocol,
            encrypted_credentials=encrypted_creds,
        )

        backup_path = None
        if body.apply_frigate_config:
            auth_stream_url = build_authenticated_rtsp_url(sanitized_url, username, password)
            backup_path = await register_camera_in_frigate(
                frigate_camera_name=frigate_name,
                rtsp_source_url=auth_stream_url,
                detect_width=body.detect_width,
                detect_height=body.detect_height,
                detect_fps=body.detect_fps,
                enabled=body.enabled,
                settings=settings,
            )

        try:
            await self.repository.create(camera)
            await self.repository.commit()
        except IntegrityError:
            await self.repository.rollback()
            if body.apply_frigate_config:
                await rollback_camera_in_frigate(frigate_name, settings, backup_path)
            raise ApplicationError(
                "DUPLICATE_CAMERA",
                "Camera could not be registered because a matching identifier already exists.",
                409,
            ) from None
        except Exception:
            await self.repository.rollback()
            if body.apply_frigate_config:
                await rollback_camera_in_frigate(frigate_name, settings, backup_path)
            raise

        return await self.get(camera.id, property_ids=frozenset({camera.property_id}))

    async def update_camera(
        self,
        camera_id: int,
        body: CameraUpdateRequest,
        property_ids: frozenset[int] | None = None,
    ) -> Camera:
        camera = await self.get(camera_id, property_ids=property_ids)
        if body.name is not None:
            camera.name = body.name.strip()
        if body.location is not None:
            camera.location = body.location.strip() or None
        if body.enabled is not None:
            camera.enabled = body.enabled
        await self.repository.commit()
        return await self.get(camera.id, property_ids=property_ids)
