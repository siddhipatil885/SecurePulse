"""Operator dispatch and self-service marshal assignment APIs."""

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.incidents import mutation_principal
from app.core.auth import Principal, require_scope
from app.core.dependencies import get_session
from app.core.exceptions import ApplicationError
from app.models import Camera, Property, PropertyMembership, SecurityEvent, User
from app.models.operations import (
    Assignment,
    AssignmentEvent,
    AuditRecord,
    MarshalProfile,
)
from app.schemas.dispatch import (
    AssignmentCommand,
    AssignmentHistoryResponse,
    AssignmentResponse,
    AvailabilityUpdate,
    DispatchRequest,
    MarshalCreate,
    MarshalResponse,
    MarshalIncidentResponse,
)
from app.core.dependencies import get_event_publisher
from app.services.dispatch_service import DispatchService


async def private(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(tags=["dispatch"], dependencies=[Depends(private)])


@router.post("/dispatch/marshals", response_model=MarshalResponse, status_code=201)
async def create_marshal(
    body: MarshalCreate,
    principal: Principal = Depends(mutation_principal),
    session: AsyncSession = Depends(get_session),
):
    if not principal.can_access_property(body.property_id):
        raise ApplicationError("FORBIDDEN", "Property access required.", 403)
    user = await session.scalar(
        select(User)
        .where(User.id == body.user_id, User.active.is_(True))
        .with_for_update()
    )
    membership = await session.scalar(
        select(PropertyMembership).where(
            PropertyMembership.user_id == body.user_id,
            PropertyMembership.property_id == body.property_id,
            PropertyMembership.role == "marshal",
            PropertyMembership.active.is_(True),
        )
    )
    if user is None or membership is None:
        raise ApplicationError(
            "INVALID_MARSHAL",
            "An active user with marshal membership is required.",
            409,
        )
    property_record = await session.get(Property, body.property_id)
    if property_record is None or not property_record.active:
        raise ApplicationError(
            "INVALID_MARSHAL", "An active property is required.", 409
        )
    if await session.scalar(
        select(MarshalProfile.id).where(MarshalProfile.user_id == body.user_id)
    ):
        raise ApplicationError(
            "PROFILE_EXISTS", "This user already has a marshal profile.", 409
        )
    profile = MarshalProfile(**body.model_dump(), active=True)
    session.add(profile)
    await session.flush()
    from uuid import uuid4

    session.add(
        AuditRecord(
            property_id=body.property_id,
            actor_subject=principal.subject,
            action="MARSHAL_PROFILE_CREATED",
            resource_type="marshal_profile",
            resource_id=str(profile.id),
            correlation_id=str(uuid4()),
            details={"user_id": body.user_id, "capacity": body.capacity},
        )
    )
    await session.commit()
    return profile


@router.get("/dispatch/marshals", response_model=list[MarshalResponse])
async def marshals(
    principal: Principal = Depends(require_scope("read")),
    session: AsyncSession = Depends(get_session),
):
    query = select(MarshalProfile).order_by(MarshalProfile.id).limit(100)
    if principal.property_ids is not None:
        query = query.where(MarshalProfile.property_id.in_(principal.property_ids))
    return (await session.scalars(query)).all()


@router.post("/incidents/{incident_id}/dispatch", response_model=AssignmentResponse)
async def dispatch(
    incident_id: int,
    body: DispatchRequest,
    principal: Principal = Depends(mutation_principal),
    session: AsyncSession = Depends(get_session),
):
    return await DispatchService(session).dispatch(incident_id, principal, body)


@router.get("/dispatch/assignments", response_model=list[AssignmentResponse])
async def assignments(
    incident_id: int | None = Query(default=None, ge=1),
    page: int = Query(1, ge=1),
    principal: Principal = Depends(require_scope("read")),
    session: AsyncSession = Depends(get_session),
):
    query = (
        select(Assignment)
        .order_by(Assignment.id.desc())
        .offset((page - 1) * 50)
        .limit(50)
    )
    if principal.property_ids is not None:
        query = query.where(Assignment.property_id.in_(principal.property_ids))
    if incident_id is not None:
        query = query.where(Assignment.security_event_id == incident_id)
    return (await session.scalars(query)).all()


@router.post(
    "/dispatch/assignments/{assignment_id}/commands", response_model=AssignmentResponse
)
async def operator_command(
    assignment_id: int,
    body: AssignmentCommand,
    principal: Principal = Depends(mutation_principal),
    session: AsyncSession = Depends(get_session),
):
    return await DispatchService(session).command(
        assignment_id, principal, body, operator=True
    )


@router.get(
    "/dispatch/assignments/{assignment_id}/history",
    response_model=list[AssignmentHistoryResponse],
)
async def history(
    assignment_id: int,
    principal: Principal = Depends(require_scope("read")),
    session: AsyncSession = Depends(get_session),
):
    query = select(Assignment).where(Assignment.id == assignment_id)
    if principal.property_ids is not None:
        query = query.where(Assignment.property_id.in_(principal.property_ids))
    if await session.scalar(query) is None:
        raise ApplicationError("ASSIGNMENT_NOT_FOUND", "Assignment not found.", 404)
    return (
        await session.scalars(
            select(AssignmentEvent)
            .where(AssignmentEvent.assignment_id == assignment_id)
            .order_by(AssignmentEvent.id)
        )
    ).all()


@router.post("/marshal/availability")
async def availability(
    body: AvailabilityUpdate,
    principal: Principal = Depends(require_scope("dispatch:respond")),
    session: AsyncSession = Depends(get_session),
):
    return await DispatchService(session).availability(principal, body)


@router.get("/marshal/assignments", response_model=list[AssignmentResponse])
async def own_assignments(
    principal: Principal = Depends(require_scope("dispatch:respond")),
    session: AsyncSession = Depends(get_session),
):
    profile = await DispatchService(session).responder_profile(principal)
    return (
        await session.scalars(
            select(Assignment)
            .where(Assignment.marshal_profile_id == profile.id)
            .order_by(Assignment.id.desc())
            .limit(50)
        )
    ).all()


@router.get(
    "/marshal/assignments/{assignment_id}/incident",
    response_model=MarshalIncidentResponse,
)
async def assigned_incident(
    assignment_id: int,
    principal: Principal = Depends(require_scope("dispatch:respond")),
    session: AsyncSession = Depends(get_session),
):
    profile = await DispatchService(session).responder_profile(principal)
    assignment = await session.scalar(
        select(Assignment).where(
            Assignment.id == assignment_id,
            Assignment.marshal_profile_id == profile.id,
            Assignment.property_id == profile.property_id,
        )
    )
    if assignment is None:
        raise ApplicationError("ASSIGNMENT_NOT_FOUND", "Assignment not found.", 404)
    incident = await session.get(SecurityEvent, assignment.security_event_id)
    camera = await session.get(Camera, incident.camera_id)
    proof = await session.scalar(
        select(AuditRecord)
        .where(
            AuditRecord.property_id == incident.property_id,
            AuditRecord.resource_type == "security_event",
            AuditRecord.resource_id == str(incident.id),
            AuditRecord.action == "INCIDENT_CONFIRMED_BY_OWNER",
        )
        .order_by(AuditRecord.id.desc())
        .limit(1)
    )
    details = proof.details if proof else {}
    return MarshalIncidentResponse(
        incident_id=incident.id,
        event_type=incident.event_type,
        severity=incident.severity,
        camera_name=camera.name,
        location=details.get("location") or camera.location,
        description=details.get("description"),
        category=details.get("category"),
    )


@router.post(
    "/marshal/assignments/{assignment_id}/commands", response_model=AssignmentResponse
)
async def marshal_command(
    assignment_id: int,
    body: AssignmentCommand,
    principal: Principal = Depends(require_scope("dispatch:respond")),
    session: AsyncSession = Depends(get_session),
):
    assignment = await DispatchService(session).command(assignment_id, principal, body)
    if assignment.status == "RESOLVED":
        incident = await session.get(SecurityEvent, assignment.security_event_id)
        await get_event_publisher().publish(incident)
    return assignment
