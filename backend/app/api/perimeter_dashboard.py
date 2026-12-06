"""Cookie-authenticated perimeter configuration for dashboard operators."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dashboard import browser_request, property_access
from app.core.dependencies import get_session
from app.api.perimeter import replace_policy, zone_response
from app.core.auth import Principal
from app.core.exceptions import ApplicationError
from app.models import Zone
from app.repositories.cameras import CameraRepository
from app.schemas.perimeter import PerimeterPolicyReplace, PerimeterPolicyResponse

router = APIRouter(
    prefix="/dashboard/properties/{property_id}/cameras/{camera_id}/perimeter-zones",
    tags=["perimeter"], dependencies=[Depends(browser_request)],
)


async def scoped_camera(property_id: int, camera_id: int, principal: Principal,
                        session: AsyncSession):
    if "write" not in principal.scopes:
        raise ApplicationError("FORBIDDEN", "Owner or dispatcher access is required.", 403)
    camera = await CameraRepository(session).get_by_id(camera_id, property_ids=principal.property_ids)
    if camera is None or camera.property_id != property_id:
        raise ApplicationError("CAMERA_NOT_FOUND", "Camera was not found.", 404)
    return camera


@router.get("", response_model=PerimeterPolicyResponse)
async def get_policy(property_id: int, camera_id: int,
                     principal: Principal = Depends(property_access),
                     session: AsyncSession = Depends(get_session)):
    camera = await scoped_camera(property_id, camera_id, principal, session)
    rows = (await session.scalars(select(Zone).where(
        Zone.camera_id == camera_id, Zone.kind == "securepulse_perimeter"
    ).order_by(Zone.id))).all()
    return PerimeterPolicyResponse(camera_id=camera.id, property_id=property_id,
                                   zones=[zone_response(row) for row in rows])


@router.put("", response_model=PerimeterPolicyResponse)
async def put_policy(property_id: int, camera_id: int, body: PerimeterPolicyReplace,
                     principal: Principal = Depends(property_access),
                     session: AsyncSession = Depends(get_session)):
    camera = await scoped_camera(property_id, camera_id, principal, session)
    return await replace_policy(camera, body, principal, session)
