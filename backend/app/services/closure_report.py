"""Build and persist incident reports in the incident transaction."""
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.exceptions import ApplicationError
from app.models import Assignment, ClosureReport, MarshalLocationHistory, NotificationAttempt, NotificationOutbox
from app.schemas.dispatch import OfferView
from app.schemas.report import IncidentReport, NotificationReport, ReportLocation

CLOSURE_STATUSES = {"RESOLVED", "CLOSED", "DISMISSED"}


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


async def build_report(session, property_id, source, source_id):
    from app.services.case_service import CaseService, assignment_filter

    service = CaseService(session)
    incident = await service.detail(property_id, source, source_id)
    timeline_page = await service.timeline(property_id, source, source_id, 1, 100)
    timeline = list(timeline_page.items)
    page = 1
    while len(timeline) < timeline_page.total:
        page += 1
        next_page = await service.timeline(property_id, source, source_id, page, 100)
        if not next_page.items:
            raise ApplicationError('REPORT_CHANGED', 'Incident history changed while generating the report. Retry.', 409)
        timeline.extend(next_page.items)
    evidence_page = await service.evidence(property_id, source, source_id, 1, 100)
    evidence = list(evidence_page.items)
    page = 1
    while len(evidence) < evidence_page.total:
        page += 1
        next_page = await service.evidence(property_id, source, source_id, page, 100)
        if not next_page.items:
            raise ApplicationError('REPORT_CHANGED', 'Incident evidence changed while generating the report. Retry.', 409)
        evidence.extend(next_page.items)
    assignments = list((await session.scalars(
        select(Assignment).where(
            Assignment.property_id == property_id,
            assignment_filter(source, source_id),
        ).order_by(Assignment.offered_at, Assignment.id)
    )).all())
    outboxes = list((await session.scalars(
        select(NotificationOutbox).where(
            NotificationOutbox.property_id == property_id,
            NotificationOutbox.security_event_id == source_id if source == 'camera'
            else NotificationOutbox.payload['reporter_incident_id'].as_integer() == source_id,
        ).order_by(NotificationOutbox.created_at, NotificationOutbox.id)
    )).all())
    notification_rows = []
    for row in outboxes:
        attempts = list((await session.scalars(
            select(NotificationAttempt).where(NotificationAttempt.outbox_id == row.id)
            .order_by(NotificationAttempt.attempt_number)
        )).all())
        notification_rows.append(NotificationReport(
            kind=row.kind,
            destination=row.destination,
            status=row.status,
            attempts=len(attempts),
            last_attempt_at=attempts[-1].attempted_at if attempts else None,
        ))
    gps = MarshalLocationHistory
    points = (await session.scalars(select(gps).join(Assignment, Assignment.id == gps.assignment_id)
        .where(gps.property_id == property_id, Assignment.property_id == property_id,
               assignment_filter(source, source_id)).order_by(gps.recorded_at, gps.id))).all()
    occurred_at = incident.occurred_at
    resolved_at = next(
        (item.occurred_at for item in reversed(timeline)
         if item.kind == "incident_status" and item.status in CLOSURE_STATUSES),
        None,
    )
    duration = (utc(resolved_at) - utc(occurred_at)).total_seconds() if resolved_at else None
    return IncidentReport(
        generated_at=datetime.now(timezone.utc),
        incident=incident,
        timeline=timeline,
        evidence=evidence,
        assignments=[OfferView.model_validate(item) for item in assignments],
        notifications=notification_rows,
        metrics={
            "response_duration_seconds": duration,
            "dispatch_count": len(assignments),
            "notification_count": len(notification_rows),
        },
        location_history=[ReportLocation.model_validate(point) for point in points],
        tracking={
            "location_history_included": bool(points),
            "latest_location_included": bool(
                incident.latest_assignment and incident.latest_assignment.responder_location
            ),
            "note": "Includes GPS points available when this report was generated.",
        },
    )


async def save_closure_report(session, property_id, source, source_id):
    if property_id is None:
        return
    await session.flush()
    # Legacy, unclaimed cameras have no operator report scope.
    report = await build_report(session, property_id, source, source_id)
    session.add(ClosureReport(
        property_id=property_id,
        security_event_id=source_id if source == "camera" else None,
        reporter_incident_id=source_id if source == "reporter" else None,
        snapshot=report.model_dump(mode="json"),
    ))


async def get_report(session, property_id, source, source_id):
    from app.services.case_service import CaseService

    incident = await CaseService(session).get(property_id, source, source_id)
    if incident.status in CLOSURE_STATUSES:
        source_column = ClosureReport.security_event_id if source == "camera" else ClosureReport.reporter_incident_id
        snapshot = await session.scalar(select(ClosureReport.snapshot).where(
            ClosureReport.property_id == property_id, source_column == source_id,
        ).order_by(ClosureReport.id.desc()).limit(1))
        if snapshot is not None:
            return IncidentReport.model_validate(snapshot)
    return await build_report(session, property_id, source, source_id)
