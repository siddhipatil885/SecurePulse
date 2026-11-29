"""Owner SOS and authenticated physical button adapter."""
import hashlib
import secrets
from fastapi import APIRouter, Depends, Header, Response, File, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from app.core.dependencies import get_session, get_event_publisher
from app.core.exceptions import ApplicationError
from app.core.reporter_auth import get_reporter
from app.api.dashboard import browser_request, current_user
from app.api.reporter import _owned_incident, _incident_response, _latest_dispatch
from app.models import PanicButton, PropertyMembership, User
from app.services.sos import trigger_sos

router = APIRouter(tags=["SOS"])
class ButtonInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)

async def owner(session, user, property_id):
    row = await session.scalar(select(PropertyMembership).where(PropertyMembership.user_id == user.id,
        PropertyMembership.property_id == property_id, PropertyMembership.active.is_(True),
        PropertyMembership.role == "owner"))
    if row is None:
        raise ApplicationError("FORBIDDEN", "Owner access is required.", 403)

async def finish(session, property_id, user, key, actor=None):
    incident = await trigger_sos(session, property_id, user, key, actor)
    await session.commit()
    await get_event_publisher().publish_case(property_id, f"reporter:{incident.id}")
    return _incident_response(await _owned_incident(incident.id, user.id, session),
        await _latest_dispatch(incident.id, session))

@router.post("/reporter/properties/{property_id}/sos", status_code=201)
async def mobile_sos(property_id: int, response: Response,
        key: str = Header(alias="X-Idempotency-Key", min_length=16, max_length=128),
        user=Depends(get_reporter), session=Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    return await finish(session, property_id, user, key)

@router.post("/dashboard/properties/{property_id}/sos", status_code=201, dependencies=[Depends(browser_request)])
async def dashboard_sos(property_id: int,
        key: str = Header(alias="X-Idempotency-Key", min_length=16, max_length=128),
        user=Depends(current_user), session=Depends(get_session)):
    return await finish(session, property_id, user, key)

@router.post("/dashboard/properties/{property_id}/panic-buttons", status_code=201, dependencies=[Depends(browser_request)])
async def register_button(property_id: int, body: ButtonInput, user=Depends(current_user), session=Depends(get_session)):
    await owner(session, user, property_id)
    token = secrets.token_urlsafe(32)
    button = PanicButton(property_id=property_id, owner_user_id=user.id, name=body.name,
        token_hash=hashlib.sha256(token.encode()).hexdigest())
    session.add(button)
    await session.commit()
    return {"id": button.id, "name": button.name, "token": token,
        "press_url": f"/api/v1/panic-buttons/{button.id}/press"}

@router.get("/dashboard/properties/{property_id}/panic-buttons", dependencies=[Depends(browser_request)])
async def list_buttons(property_id: int, user=Depends(current_user), session=Depends(get_session)):
    await owner(session, user, property_id)
    rows = (await session.scalars(select(PanicButton).where(PanicButton.property_id == property_id,
        PanicButton.active.is_(True)))).all()
    return [{"id": row.id, "name": row.name} for row in rows]

@router.delete("/dashboard/properties/{property_id}/panic-buttons/{button_id}", status_code=204, dependencies=[Depends(browser_request)])
async def revoke_button(property_id: int, button_id: int, user=Depends(current_user), session=Depends(get_session)):
    await owner(session, user, property_id)
    row = await session.get(PanicButton, button_id)
    if row is None or row.property_id != property_id:
        raise ApplicationError("NOT_FOUND", "Button not found.", 404)
    row.active = False
    await session.commit()

@router.post("/panic-buttons/{button_id}/press", status_code=201)
async def press_button(button_id: int, response: Response,
        token: str = Header(alias="X-Panic-Token", min_length=32, max_length=128),
        key: str = Header(alias="X-Idempotency-Key", min_length=16, max_length=128), session=Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    button = await session.get(PanicButton, button_id)
    if not button or not button.active or not secrets.compare_digest(button.token_hash, hashlib.sha256(token.encode()).hexdigest()):
        raise ApplicationError("FORBIDDEN", "Invalid panic button credential.", 403)
    user = await session.get(User, button.owner_user_id)
    if user is None:
        raise ApplicationError("FORBIDDEN", "Button owner is unavailable.", 403)
    incident = await finish(session, button.property_id, user,
        f"button:{button_id}:" + hashlib.sha256(key.encode()).hexdigest(), f"panic-button:{button.id}")
    # Devices receive a receipt only, never the owner's private evidence.
    return {"id": incident.id, "status": incident.status, "dispatch": incident.dispatch}


@router.post("/dashboard/properties/{property_id}/sos/{incident_id}/evidence", dependencies=[Depends(browser_request)])
async def sos_evidence(property_id: int, incident_id: int, file: UploadFile = File(...),
        key: str = Header(alias="X-Idempotency-Key", min_length=16, max_length=128),
        user=Depends(current_user), session=Depends(get_session)):
    from app.api.reporter import upload_reporter_evidence
    await owner(session, user, property_id)
    incident = await _owned_incident(incident_id, user.id, session)
    if incident.property_id != property_id or incident.incident_type != "SOS":
        raise ApplicationError("NOT_FOUND", "SOS not found.", 404)
    return await upload_reporter_evidence(incident_id, file, key, user, session)
