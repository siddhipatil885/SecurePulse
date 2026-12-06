"""Read and replace perimeter zones for an authorized camera."""

from fastapi import APIRouter, Depends
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import uuid4

from app.core.dependencies import get_session
from app.core.auth import Principal, require_scope
from app.core.exceptions import ApplicationError
from app.models import AuditRecord, Camera, Zone
from app.repositories.cameras import CameraRepository
from app.schemas.perimeter import (PerimeterPolicyReplace, PerimeterPolicyResponse,
    PerimeterZoneResponse)

router = APIRouter(prefix="/cameras/{camera_id}/perimeter-zones", tags=["perimeter"])


async def authorized_camera(camera_id: int, principal: Principal, session: AsyncSession):
    camera = await CameraRepository(session).get_by_id(camera_id, property_ids=principal.property_ids)
    if camera is None:
        raise ApplicationError("CAMERA_NOT_FOUND", "Camera was not found.", 404)
    return camera


def zone_response(row: Zone) -> PerimeterZoneResponse:
    policy = row.policy if isinstance(row.policy, dict) else {}
    coordinates = row.coordinates if isinstance(row.coordinates, list) else []
    return PerimeterZoneResponse(
        id=row.id, external_id=row.external_id, name=row.name,
        polygon=[{"x": point[0], "y": point[1]} for point in coordinates
                 if isinstance(point, (list, tuple)) and len(point) == 2],
        active=row.active, sensitivity=policy.get("sensitivity", 3),
        high_security=policy.get("high_security", False),
        minimum_confidence=policy.get("minimum_confidence", 0.5),
        minimum_dwell_seconds=policy.get("minimum_dwell_seconds", 0),
        repeated_approach_threshold=policy.get("repeated_approach_threshold", 3),
        repeated_approach_window_seconds=policy.get("repeated_approach_window_seconds", 600),
        restricted_hours=policy.get("restricted_hours", []),
        timezone=policy.get("timezone", "Asia/Kolkata"),
    )


async def replace_policy(camera, body: PerimeterPolicyReplace, principal: Principal,
                         session: AsyncSession) -> PerimeterPolicyResponse:
    camera_id = camera.id
    # Serialize full replacements for one camera, including two first saves.
    await session.execute(select(Camera.id).where(Camera.id == camera_id).with_for_update())
    collisions = await session.scalar(select(Zone.id).where(
        Zone.camera_id == camera_id, Zone.kind != "securepulse_perimeter",
        Zone.external_id.in_([item.external_id for item in body.zones]),
    ).limit(1))
    if collisions is not None:
        raise ApplicationError("ZONE_ID_CONFLICT", "A zone ID is already used by another camera rule. Choose a different ID.", 409)
    existing = list((await session.scalars(select(Zone).where(
        Zone.camera_id == camera_id, Zone.kind == "securepulse_perimeter"
    ))).all())
    by_external_id = {row.external_id: row for row in existing}
    keep = set()
    for item in body.zones:
        keep.add(item.external_id)
        policy = {
            "sensitivity": item.sensitivity,
            "high_security": item.high_security,
            "minimum_confidence": item.minimum_confidence,
            "minimum_dwell_seconds": item.minimum_dwell_seconds,
            "repeated_approach_threshold": item.repeated_approach_threshold,
            "repeated_approach_window_seconds": item.repeated_approach_window_seconds,
            "restricted_hours": [window.model_dump(mode="json") for window in item.restricted_hours],
            "timezone": item.timezone,
            "coordinate_space": "normalized",
        }
        row = by_external_id.get(item.external_id)
        if row is None:
            row = Zone(camera_id=camera_id, external_id=item.external_id,
                       name=item.name, kind="securepulse_perimeter")
            session.add(row)
        row.name = item.name
        row.kind = "securepulse_perimeter"
        row.coordinates = [[point.x, point.y] for point in item.polygon]
        row.active = item.active
        row.policy = policy
    removed_ids = [row.id for row in existing if row.external_id not in keep]
    if removed_ids:
        await session.execute(delete(Zone).where(Zone.id.in_(removed_ids)))
    session.add(AuditRecord(property_id=camera.property_id, actor_subject=principal.subject,
        action="PERIMETER_POLICY_REPLACED", resource_type="camera", resource_id=str(camera_id),
        correlation_id=f"perimeter-policy:{camera_id}:{uuid4().hex}",
        details={"zone_count": len(body.zones), "active_zone_count": sum(z.active for z in body.zones)}))
    await session.commit()
    rows = (await session.scalars(select(Zone).where(
        Zone.camera_id == camera_id, Zone.kind == "securepulse_perimeter"
    ).order_by(Zone.id))).all()
    return PerimeterPolicyResponse(camera_id=camera.id, property_id=camera.property_id,
                                   zones=[zone_response(row) for row in rows])


@router.get("", response_model=PerimeterPolicyResponse)
async def get_perimeter_policy(camera_id: int, principal: Principal = Depends(require_scope("read")),
                               session: AsyncSession = Depends(get_session)):
    camera = await authorized_camera(camera_id, principal, session)
    rows = (await session.scalars(select(Zone).where(
        Zone.camera_id == camera_id, Zone.kind == "securepulse_perimeter"
    ).order_by(Zone.id))).all()
    return PerimeterPolicyResponse(camera_id=camera.id, property_id=camera.property_id,
                                   zones=[zone_response(row) for row in rows])


@router.put("", response_model=PerimeterPolicyResponse)
async def replace_perimeter_policy(camera_id: int, body: PerimeterPolicyReplace,
                                   principal: Principal = Depends(require_scope("write")),
                                   session: AsyncSession = Depends(get_session)):
    camera = await authorized_camera(camera_id, principal, session)
    return await replace_policy(camera, body, principal, session)
