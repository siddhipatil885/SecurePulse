"""Unified operator cases without replacing mobile or camera incident endpoints."""
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

import jwt
from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dashboard import browser_request, property_access
from app.api import evidence as evidence_api
from app.api.report_exports import media_bundle, printable_report
from app.core.auth import Principal
from app.core.config import get_settings
from app.core.dependencies import get_session, get_event_publisher, get_mutation_rate_limiter
from app.core.exceptions import ApplicationError
from app.models import Assignment, AssignmentMessage, AuditRecord, MarshalAvailability, MarshalEvidence, MarshalLocationHistory, MarshalProfile, MarshalPropertyCapability, NotificationAttempt, NotificationOutbox, PropertyMembership, PropertyOperationsPolicy, User
from app.repositories.dispatch import DispatchRepository
from app.schemas.case import (AssignmentCancel, CaseAssignmentPage, CaseCommand, CaseDetail,
    CaseEvidencePage, CaseOffer, CasePage, CaseSeverity, CaseSource, CaseStatus, CaseTimelinePage,
    MarshalFleetAssignment, MarshalFleetItem, OperatorMarshal, RankedCameraOffer)
from app.schemas.dispatch import AssignmentTeamMember, DispatchOutcome, OfferView, SupervisorReview
from app.schemas.report import IncidentReport
from app.services.closure_report import get_report
from app.services.case_service import CaseService, assignment_filter
from app.services.dispatch_service import DispatchService
from app.services.reporter_storage import HEADERS, ReporterStorage

router = APIRouter(prefix="/dashboard/properties/{property_id}/cases", tags=["operator-cases"],
                   dependencies=[Depends(browser_request)])


class OperationsPolicyInput(BaseModel):
    severity_routes: dict[Literal["HIGH", "CRITICAL"], list[str]] = Field(default_factory=dict)
    breach_recipients: list[str] = Field(default_factory=list)
    camera_auto_dispatch_enabled: bool = False
    camera_auto_dispatch_min_severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "HIGH"
    camera_auto_dispatch_required_capabilities: list[str] = Field(default_factory=list, max_length=20)
    response_deadline_seconds: int = Field(default=300, ge=30, le=86400)

    @field_validator("severity_routes")
    @classmethod
    def validate_routes(cls, routes):
        for destinations in routes.values():
            if len(destinations) > 20 or any(not _valid_alert_destination(item) for item in destinations):
                raise ValueError("Alert routes must use a supported explicit destination.")
        return routes

    @field_validator("breach_recipients")
    @classmethod
    def validate_recipients(cls, items):
        if len(items) > 20 or any(not _valid_alert_destination(item) for item in items):
            raise ValueError("Breach recipients must use a supported explicit destination.")
        return items

    @field_validator("camera_auto_dispatch_required_capabilities")
    @classmethod
    def normalize_capabilities(cls, values):
        return list(dict.fromkeys(value.strip().lower() for value in values if value.strip()))


def _valid_alert_destination(value: str) -> bool:
    import re
    return bool(re.fullmatch(r"(?:sms|voice|whatsapp):\+[1-9][0-9]{6,14}|email:[^\s@]+@[^\s@]+\.[^\s@]+|emergency:(?:police|fire|ambulance)", value))


def _policy_json(policy):
    if policy is None:
        return {"severity_routes": {}, "breach_recipients": [], "camera_auto_dispatch_enabled": False,
                "camera_auto_dispatch_min_severity": "HIGH", "camera_auto_dispatch_required_capabilities": [],
                "response_deadline_seconds": 300}
    return {field: getattr(policy, field) for field in OperationsPolicyInput.model_fields}


async def operator(principal: Principal = Depends(property_access)) -> Principal:
    # Property-wide manual reports contain private descriptions/evidence. Existing
    # reporter users keep their original own-report API, not this operator queue.
    if "write" not in principal.scopes:
        raise ApplicationError("FORBIDDEN", "Owner or dispatcher access is required.", 403)
    return principal


async def mutation(principal: Principal = Depends(operator)) -> Principal:
    retry = await get_mutation_rate_limiter().check(principal.subject)
    if retry is not None:
        raise ApplicationError("RATE_LIMITED", "Too many changes. Try again shortly.", 429, {"Retry-After": str(retry)})
    return principal


@router.get("/operations-policy")
async def get_operations_policy(property_id: int, principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    policy = await session.get(PropertyOperationsPolicy, property_id)
    return _policy_json(policy)


@router.put("/operations-policy")
async def update_operations_policy(property_id: int, body: OperationsPolicyInput, principal: Principal = Depends(mutation), session: AsyncSession = Depends(get_session)):
    policy = await session.get(PropertyOperationsPolicy, property_id)
    if policy is None:
        policy = PropertyOperationsPolicy(property_id=property_id)
        session.add(policy)
    for field, value in body.model_dump().items():
        setattr(policy, field, value)
    session.add(AuditRecord(property_id=property_id, actor_subject=principal.subject,
        action="PROPERTY_OPERATIONS_POLICY_UPDATED", resource_type="property", resource_id=str(property_id),
        correlation_id=str(uuid4()), details={"fields": sorted(body.model_fields_set)}))
    result = _policy_json(policy)
    await session.commit()
    return result


@router.get("", response_model=CasePage)
async def list_cases(property_id: int, source: CaseSource | None = None, status: CaseStatus | None = None,
                     severity: CaseSeverity | None = None,
                     page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
                     principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    return await CaseService(session).list(property_id, source=source, status=status, severity=severity,
                                          page=page, page_size=page_size)


@router.get("/overview")
async def overview(property_id: int, principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    return await CaseService(session).overview(property_id)


@router.get("/analytics/response-times")
async def response_analytics(property_id: int, principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    return await CaseService(session).response_analytics(property_id)


@router.get("/eligible-marshals", response_model=list[OperatorMarshal])
async def eligible_marshals(property_id: int, principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    items = await DispatchRepository(session).eligible_marshals(property_id, datetime.now(timezone.utc) - timedelta(minutes=5))
    users = {user.id: user for user in (await session.scalars(select(User).where(User.id.in_([item.user_id for item in items])))).all()} if items else {}
    capabilities = {}
    if items:
        rows = (await session.execute(select(MarshalPropertyCapability.marshal_profile_id,
            MarshalPropertyCapability.capability).where(MarshalPropertyCapability.property_id == property_id,
            MarshalPropertyCapability.marshal_profile_id.in_([item.id for item in items])))).all()
        for profile_id, capability in rows:
            capabilities.setdefault(profile_id, []).append(capability)
    return [OperatorMarshal(id=item.id, name=users[item.user_id].display_name,
        service_area=item.service_area, capacity=item.capacity,
        capabilities=sorted(capabilities.get(item.id, []))) for item in items]


@router.get("/marshal-fleet", response_model=list[MarshalFleetItem])
async def marshal_fleet(property_id: int, principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    """Property-scoped fleet status; precise GPS appears only for active local assignments."""
    rows = (await session.execute(select(MarshalProfile, User).join(User, User.id == MarshalProfile.user_id)
        .join(PropertyMembership, PropertyMembership.user_id == User.id).where(
            PropertyMembership.property_id == property_id, PropertyMembership.active.is_(True),
            PropertyMembership.role == "marshal").order_by(MarshalProfile.id))).all()
    profiles = [profile for profile, _user in rows]
    if not profiles:
        return []
    ids = [profile.id for profile in profiles]
    now = datetime.now(timezone.utc)
    availability_rows = (await session.scalars(select(MarshalAvailability).where(
        MarshalAvailability.marshal_profile_id.in_(ids)))).all()
    availability = {item.marshal_profile_id: item for item in availability_rows}
    assignments = (await session.scalars(select(Assignment).where(Assignment.property_id == property_id,
        Assignment.marshal_profile_id.in_(ids), DispatchService._capacity_filter(now))
        .order_by(Assignment.offered_at.desc(), Assignment.id.desc()))).all()
    assignments_by_profile = {}
    for assignment in assignments:
        assignments_by_profile.setdefault(assignment.marshal_profile_id, []).append(assignment)
    load_rows = (await session.execute(select(Assignment.marshal_profile_id, func.count(Assignment.id))
        .where(Assignment.marshal_profile_id.in_(ids), DispatchService._capacity_filter(now))
        .group_by(Assignment.marshal_profile_id))).all()
    active_loads = dict(load_rows)
    capability_rows = (await session.execute(select(MarshalPropertyCapability.marshal_profile_id,
        MarshalPropertyCapability.capability).where(MarshalPropertyCapability.property_id == property_id,
        MarshalPropertyCapability.marshal_profile_id.in_(ids)))).all()
    capabilities = {}
    for profile_id, capability in capability_rows:
        capabilities.setdefault(profile_id, []).append(capability)
    move_assignment_by_profile = {}
    for profile in profiles:
        move_assignment_by_profile[profile.id] = next((item for item in assignments_by_profile.get(profile.id, [])
            if item.status in {"ACCEPTED", "EN_ROUTE", "ON_SCENE", "INVESTIGATING", "PENDING_REVIEW"}), None)
    move_ids = [item.id for item in move_assignment_by_profile.values() if item]
    location_rows = (await session.scalars(select(MarshalLocationHistory).where(
        MarshalLocationHistory.property_id == property_id,
        MarshalLocationHistory.assignment_id.in_(move_ids),
        MarshalLocationHistory.recorded_at >= now - timedelta(minutes=2),
    ).order_by(MarshalLocationHistory.recorded_at.desc(), MarshalLocationHistory.id.desc()))).all() if move_ids else []
    location_by_assignment = {}
    for point in location_rows:
        location_by_assignment.setdefault(point.assignment_id, point)
    result = []
    for profile, user in rows:
        current = availability.get(profile.id)
        updated = current.updated_at if current else None
        if updated is not None and updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        fresh = bool(updated and updated >= now - timedelta(minutes=5))
        local_assignments = assignments_by_profile.get(profile.id, [])
        active_load = active_loads.get(profile.id, 0)
        move_assignment = move_assignment_by_profile.get(profile.id)
        current_location = None
        point = location_by_assignment.get(move_assignment.id) if move_assignment else None
        if point:
            current_location = {"latitude": point.latitude, "longitude": point.longitude,
                "accuracy_m": point.accuracy_m, "heading": point.heading,
                "speed_mps": point.speed_mps, "updated_at": point.recorded_at}
        is_active = bool(profile.active and user.active)
        verified = profile.verification_status == "APPROVED"
        is_on_duty = bool(is_active and verified and fresh and current and current.on_duty)
        result.append(MarshalFleetItem(marshal_profile_id=profile.id, name=user.display_name,
            service_area=profile.service_area, active=is_active,
            verification_status=profile.verification_status,
            on_duty=is_on_duty,
            available=bool(is_on_duty and current.available and active_load < profile.capacity),
            availability_updated_at=updated, capabilities=sorted(capabilities.get(profile.id, [])),
            assignments=[MarshalFleetAssignment(id=item.id,
                source="camera" if item.security_event_id is not None else "reporter",
                source_id=item.security_event_id if item.security_event_id is not None else item.reporter_incident_id,
                status=item.status, team_key=item.team_key) for item in local_assignments],
            current_location=current_location))
    return result


@router.get("/{source}/{source_id}", response_model=CaseDetail)
async def detail(property_id: int, source: CaseSource, source_id: int,
                 principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    return await CaseService(session).detail(property_id, source, source_id)


@router.get("/{source}/{source_id}/timeline", response_model=CaseTimelinePage)
async def timeline(property_id: int, source: CaseSource, source_id: int,
                   page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
                   principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    return await CaseService(session).timeline(property_id, source, source_id, page, page_size)


@router.get("/{source}/{source_id}/evidence", response_model=CaseEvidencePage)
async def evidence(property_id: int, source: CaseSource, source_id: int,
                   page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
                   principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    result = await CaseService(session).evidence(property_id, source, source_id, page, page_size)
    await audit(session, property_id, source, source_id, principal.subject, "CASE_EVIDENCE_LISTED")
    return result


@router.get("/{source}/{source_id}/report", response_model=IncidentReport)
async def report(property_id: int, source: CaseSource, source_id: int,
                 principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    result = await get_report(session, property_id, source, source_id)
    await audit(session, property_id, source, source_id, principal.subject, "CASE_REPORT_GENERATED")
    return result


@router.get("/{source}/{source_id}/report/export")
async def export_report(property_id: int, source: CaseSource, source_id: int,
                        format: Literal["html", "zip"], principal: Principal = Depends(operator),
                        session: AsyncSession = Depends(get_session)):
    report = await get_report(session, property_id, source, source_id)
    if format == "zip":
        content = await media_bundle(session, ReporterStorage(get_settings()), report)
        media_type = "application/zip"
    else:
        content = printable_report(report)
        media_type = "text/html"
    await audit(session, property_id, source, source_id, principal.subject, "CASE_REPORT_EXPORTED", {"format": format})
    filename = f"property-{property_id}-{source}-incident-{source_id}-report.{format}"
    return Response(content, media_type=media_type, headers={
        **HEADERS, "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    })


async def audit(session, property_id, source, source_id, actor, action, details=None):
    session.add(AuditRecord(property_id=property_id, actor_subject=actor, action=action,
        resource_type=f"{source}_incident", resource_id=str(source_id), correlation_id=str(uuid4()), details=details or {}))
    await session.commit()


@router.post("/{source}/{source_id}/commands", response_model=CaseDetail)
async def command(property_id: int, source: CaseSource, source_id: int, body: CaseCommand,
                  principal: Principal = Depends(mutation), session: AsyncSession = Depends(get_session)):
    result = await CaseService(session).command(property_id, source, source_id, body, principal.subject)
    await publish(property_id, source, source_id)
    return result


async def publish(property_id, source, source_id):
    await get_event_publisher().publish_case(property_id, f"{source}:{source_id}")


@router.get("/{source}/{source_id}/assignments", response_model=CaseAssignmentPage)
async def assignments(property_id: int, source: CaseSource, source_id: int,
                      page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
                      principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    await CaseService(session).get(property_id, source, source_id)
    statement = select(Assignment).where(Assignment.property_id == property_id, assignment_filter(source, source_id))
    total = await session.scalar(select(func.count()).select_from(statement.subquery()))
    items = list((await session.scalars(statement.order_by(Assignment.offered_at.desc(), Assignment.id.desc())
                                      .offset((page - 1) * page_size).limit(page_size))).all())
    team_keys = {item.team_key for item in items if item.team_key}
    members_by_team = {}
    if team_keys:
        rows = (await session.execute(select(Assignment, User.display_name).join(
            MarshalProfile, MarshalProfile.id == Assignment.marshal_profile_id).join(
            User, User.id == MarshalProfile.user_id).where(Assignment.property_id == property_id,
            Assignment.team_key.in_(team_keys)).order_by(Assignment.id))).all()
        for member, name in rows:
            members_by_team.setdefault(member.team_key, []).append(AssignmentTeamMember(
                assignment_id=member.id, marshal_profile_id=member.marshal_profile_id,
                name=name, status=member.status, role=member.team_role))
    response_items = []
    for item in items:
        view = OfferView.model_validate(item)
        view.team_members = members_by_team.get(item.team_key, []) if item.team_key else []
        response_items.append(view)
    return CaseAssignmentPage(items=response_items, total=total, page=page, page_size=page_size)


@router.post("/{source}/{source_id}/offers", response_model=OfferView, status_code=201)
async def offer(property_id: int, source: CaseSource, source_id: int, body: CaseOffer,
                principal: Principal = Depends(mutation), session: AsyncSession = Depends(get_session)):
    # Verify even a replay against this path, not just the submitted key.
    await CaseService(session).get(property_id, source, source_id)
    item = await DispatchService(session).create_offer(property_id=property_id,
        incident_id=source_id if source == "camera" else None,
        reporter_incident_id=source_id if source == "reporter" else None,
        marshal_profile_id=body.marshal_profile_id, expires_in_seconds=body.expires_in_seconds,
        idempotency_key=body.idempotency_key, actor_subject=principal.subject,
        required_capabilities=set(body.required_capabilities))
    await session.commit()
    await publish(property_id, source, source_id)
    return item


@router.post("/camera/{source_id}/ranked-offer", response_model=DispatchOutcome)
async def camera_ranked_offer(
    property_id: int, source_id: int, body: RankedCameraOffer,
    principal: Principal = Depends(mutation), session: AsyncSession = Depends(get_session),
):
    assignment = await DispatchService(session).dispatch_next(
        incident_id=source_id, property_id=property_id, expires_in_seconds=body.expires_in_seconds,
        actor_subject=principal.subject, correlation_id=body.idempotency_key,
        required_capabilities=set(body.required_capabilities), require_verified_location=True,
        request_key=body.idempotency_key,
    )
    await session.commit()
    await publish(property_id, "camera", source_id)
    if assignment is None:
        return DispatchOutcome(status="ESCALATED", incident_id=source_id,
                               reason="No eligible marshal with a recent, accurate location or the offer limit was reached.")
    return DispatchOutcome(status="OFFERED", incident_id=source_id, assignment=assignment)


@router.post("/{source}/{source_id}/assignments/{assignment_id}/cancel", response_model=OfferView)
async def cancel(property_id: int, source: CaseSource, source_id: int, assignment_id: int, body: AssignmentCancel,
                 principal: Principal = Depends(mutation), session: AsyncSession = Depends(get_session)):
    await CaseService(session).get(property_id, source, source_id, lock=True)
    item = await session.scalar(select(Assignment).where(Assignment.id == assignment_id,
        Assignment.property_id == property_id, assignment_filter(source, source_id)).with_for_update())
    if item is None:
        raise ApplicationError("ASSIGNMENT_NOT_FOUND", "The assignment does not exist for this incident.", 404)
    if item.version != body.expected_version:
        raise ApplicationError("OFFER_CONFLICT", "The assignment has changed. Reload before cancelling.", 409)
    result = await DispatchService(session).cancel(offer_id=item.id, actor_subject=principal.subject)
    await session.commit()
    await publish(property_id, source, source_id)
    return result


def _assignment_thread(item: Assignment) -> str:
    return f"team:{item.team_key}" if item.team_key else f"assignment:{item.id}"


async def _case_assignment(property_id, source, source_id, assignment_id, session):
    await CaseService(session).get(property_id, source, source_id)
    item = await session.scalar(select(Assignment).where(Assignment.id == assignment_id,
        Assignment.property_id == property_id, assignment_filter(source, source_id)))
    if item is None:
        raise ApplicationError("ASSIGNMENT_NOT_FOUND", "The assignment does not belong to this incident.", 404)
    return item


@router.post("/{source}/{source_id}/assignments/{assignment_id}/review", response_model=OfferView)
async def review_case_assignment(property_id: int, source: CaseSource, source_id: int, assignment_id: int,
        body: SupervisorReview, principal: Principal = Depends(mutation), session: AsyncSession = Depends(get_session)):
    item = await _case_assignment(property_id, source, source_id, assignment_id, session)
    if item.status != "PENDING_REVIEW":
        raise ApplicationError("REVIEW_CONFLICT", "This response is not waiting for supervisor review.", 409)
    result = await DispatchService(session).supervisor_review(offer_id=item.id,
        expected_version=body.expected_version, approved=body.approved, reason=body.reason,
        actor_subject=principal.subject)
    await session.commit()
    await publish(property_id, source, source_id)
    return result


@router.get("/{source}/{source_id}/assignments/{assignment_id}/messages")
async def case_messages(property_id: int, source: CaseSource, source_id: int, assignment_id: int,
        after_id: int = Query(0, ge=0), principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    item = await _case_assignment(property_id, source, source_id, assignment_id, session)
    rows = (await session.execute(select(AssignmentMessage, User.display_name).join(
        User, User.id == AssignmentMessage.sender_user_id).where(
        AssignmentMessage.thread_key == _assignment_thread(item), AssignmentMessage.id > after_id
    ).order_by(AssignmentMessage.id).limit(100))).all()
    return {"items": [{"id": message.id, "sender": display_name, "body": message.body,
        "created_at": message.created_at} for message, display_name in rows]}


@router.post("/{source}/{source_id}/assignments/{assignment_id}/messages", status_code=201)
async def case_send_message(property_id: int, source: CaseSource, source_id: int, assignment_id: int,
        body: dict, principal: Principal = Depends(mutation), session: AsyncSession = Depends(get_session)):
    from pydantic import TypeAdapter
    from app.api.marshal import MessageCreate
    message_body = TypeAdapter(MessageCreate).validate_python(body)
    item = await _case_assignment(property_id, source, source_id, assignment_id, session)
    if item.status not in {"ACCEPTED", "EN_ROUTE", "ON_SCENE", "INVESTIGATING", "PENDING_REVIEW"}:
        raise ApplicationError("ASSIGNMENT_NOT_ACTIVE", "This assignment conversation is closed.", 409)
    try:
        sender_id = int(principal.subject.split(":")[-1])
    except ValueError:
        raise ApplicationError("FORBIDDEN", "The signed-in user cannot send assignment messages.", 403) from None
    text = message_body.body.strip()
    if not text:
        raise ApplicationError("INVALID_MESSAGE", "Enter a message.", 422)
    existing = await session.scalar(select(AssignmentMessage).where(
        AssignmentMessage.sender_user_id == sender_id, AssignmentMessage.client_message_id == message_body.client_message_id))
    if existing is None:
        existing = AssignmentMessage(assignment_id=item.id, property_id=property_id, sender_user_id=sender_id,
            thread_key=_assignment_thread(item), client_message_id=message_body.client_message_id, body=text)
        session.add(existing)
        session.add(AuditRecord(property_id=property_id, actor_subject=principal.subject,
            action="ASSIGNMENT_MESSAGE_SENT", resource_type="assignment", resource_id=str(item.id),
            correlation_id=f"message:{message_body.client_message_id}", details={}))
    await session.commit()
    await publish(property_id, source, source_id)
    return {"id": existing.id, "body": existing.body}


@router.post("/{source}/{source_id}/evidence/{evidence_id}/access")
async def grant(property_id: int, source: CaseSource, source_id: int, evidence_id: int,
                media_source: str = Query("incident", pattern="^(incident|marshal)$"),
                assignment_id: int | None = Query(None, ge=1),
                principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    if media_source == "marshal":
        if assignment_id is None:
            raise ApplicationError("EVIDENCE_NOT_FOUND", "The requested evidence does not exist.", 404)
        assignment = await _case_assignment(property_id, source, source_id, assignment_id, session)
        item = await session.scalar(select(MarshalEvidence).where(MarshalEvidence.id == evidence_id,
            MarshalEvidence.assignment_id == assignment.id, MarshalEvidence.property_id == property_id))
        if item is None:
            raise ApplicationError("EVIDENCE_NOT_FOUND", "The requested evidence does not exist.", 404)
        await ReporterStorage(get_settings()).ensure(item.file_path)
    else:
        incident, item = await CaseService(session).evidence_record(property_id, source, source_id, evidence_id)
        if source == "reporter":
            await ReporterStorage(get_settings()).ensure(item.file_path)
        elif not evidence_api.frigate_snapshot(item, incident) and not evidence_api.frigate_clip(item, incident):
            evidence_api.media_path(item.file_path)
    settings = get_settings()
    expires = datetime.now(timezone.utc) + timedelta(seconds=60)
    token = jwt.encode({"aud": "operator-case-evidence", "sub": principal.subject, "exp": expires,
        "source": source, "source_id": source_id, "property_id": property_id, "evidence_id": evidence_id,
        "media_source": media_source, "assignment_id": assignment_id},
        settings.jwt_secret, algorithm=settings.jwt_algorithm)
    await audit(session, property_id, source, source_id, principal.subject, "CASE_EVIDENCE_ACCESS_GRANTED", {"evidence_id": evidence_id})
    suffix = f"?media_source=marshal&assignment_id={assignment_id}&grant={token}" if media_source == "marshal" else f"?grant={token}"
    return {"url": f"/api/v1/dashboard/properties/{property_id}/cases/{source}/{source_id}/evidence/{evidence_id}/content{suffix}",
            "expires_at": expires.isoformat()}


@router.get("/{source}/{source_id}/evidence/{evidence_id}/content")
async def content(property_id: int, source: CaseSource, source_id: int, evidence_id: int,
                  media_source: str = Query("incident", pattern="^(incident|marshal)$"),
                  assignment_id: int | None = Query(None, ge=1),
                  grant: str = Query(min_length=1, max_length=4096),
                  range_header: str | None = Header(None, alias="Range"),
                  principal: Principal = Depends(operator), session: AsyncSession = Depends(get_session)):
    settings = get_settings()
    try:
        claims = jwt.decode(grant, settings.jwt_secret, algorithms=[settings.jwt_algorithm], audience="operator-case-evidence",
            options={"require": ["aud", "exp", "sub", "source", "source_id", "property_id", "evidence_id", "media_source"]})
        # Incident media has an explicit null assignment binding. PyJWT's
        # required-claim check rejects nulls, so check presence separately.
        if "assignment_id" not in claims:
            raise ValueError("Missing assignment binding")
        if (claims["sub"], claims["source"], claims["source_id"], claims["property_id"], claims["evidence_id"], claims["media_source"], claims["assignment_id"]) != (
                principal.subject, source, source_id, property_id, evidence_id, media_source, assignment_id):
            raise ValueError("Grant binding mismatch")
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise ApplicationError("INVALID_MEDIA_GRANT", "The evidence grant is invalid or expired.", 401) from None
    if media_source == "marshal":
        if assignment_id is None:
            raise ApplicationError("EVIDENCE_NOT_FOUND", "The requested evidence does not exist.", 404)
        assignment = await _case_assignment(property_id, source, source_id, assignment_id, session)
        item = await session.scalar(select(MarshalEvidence).where(MarshalEvidence.id == evidence_id,
            MarshalEvidence.assignment_id == assignment.id, MarshalEvidence.property_id == property_id))
        if item is None:
            raise ApplicationError("EVIDENCE_NOT_FOUND", "The requested evidence does not exist.", 404)
        await audit(session, property_id, source, source_id, principal.subject, "CASE_EVIDENCE_CONTENT_ACCESSED", {"evidence_id": evidence_id, "assignment_id": assignment_id})
        return await ReporterStorage(settings).serve(item.file_path, item.media_type, range_header)
    incident, item = await CaseService(session).evidence_record(property_id, source, source_id, evidence_id)
    if source == "camera":
        return await evidence_api.serve_evidence(item, incident, principal, session)
    if item.media_type not in {"image/jpeg", "image/png", "video/mp4"}:
        raise ApplicationError("UNSUPPORTED_MEDIA", "This evidence format cannot be viewed.", 415)
    await audit(session, property_id, source, source_id, principal.subject, "CASE_EVIDENCE_CONTENT_ACCESSED", {"evidence_id": evidence_id})
    return await ReporterStorage(settings).serve(item.file_path, item.media_type, range_header)
