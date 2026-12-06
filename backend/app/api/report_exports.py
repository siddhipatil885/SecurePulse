"""Private printable and ZIP exports for an authorized incident report."""
import asyncio
from contextlib import aclosing
from html import escape
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

from fastapi.responses import FileResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.api import evidence
from app.core.exceptions import ApplicationError
from app.models import Assignment, MarshalEvidence
from app.services.case_service import CaseService, assignment_filter

BUNDLE_LIMIT = 50 * 1024 * 1024
BUNDLE_MEDIA_LIMIT = 100
EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "video/mp4": ".mp4", "video/webm": ".webm"}


def printable_report(report):
    def cell(value):
        return escape(str(value)) if value is not None else "—"

    def table(title, headers, rows):
        headings = "".join(f"<th>{cell(header)}</th>" for header in headers)
        body = "".join("<tr>" + "".join(f"<td>{cell(value)}</td>" for value in row) + "</tr>" for row in rows)
        return f"<h2>{title}</h2><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table>" if body else f"<h2>{title}</h2><p>No records.</p>"

    case = report.incident
    sections = [
        table("Incident", ("Field", "Value"), [
            ("Property", case.property_id), ("Status", case.status), ("Type", case.incident_type),
            ("Severity", case.severity), ("Reported at", case.occurred_at),
            ("Address", case.location.address), ("Description", case.description),
            ("Response duration (seconds)", report.metrics.get("response_duration_seconds")),
        ]),
        table("Timeline", ("Time", "Status", "Actor", "Assignment", "Notes"),
              ((x.occurred_at, x.status, x.actor_subject, x.assignment_id, x.reason) for x in report.timeline)),
        table("Assignments", ("ID", "Marshal profile", "Status", "Offered at", "Closed at"),
              ((x.id, x.marshal_profile_id, x.status, x.offered_at, x.closed_at) for x in report.assignments)),
        table("Notifications", ("Type", "Destination", "Status", "Attempts"),
              ((x.kind, x.destination, x.status, x.attempts) for x in report.notifications)),
        table("Evidence", ("ID", "Kind", "Name", "Assignment"),
              ((x.id, x.kind, x.original_filename, x.assignment_id) for x in report.evidence)),
        table("GPS history", ("Assignment", "Recorded at", "Latitude", "Longitude", "Accuracy (m)"),
              ((x.assignment_id, x.recorded_at, x.latitude, x.longitude, x.accuracy_m) for x in report.location_history)),
    ]
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>Incident report</title>'
        '<style>body{font:15px system-ui;margin:2rem;color:#161616}table{width:100%;border-collapse:collapse}'
        'td,th{padding:.4rem;border:1px solid #aaa;text-align:left;overflow-wrap:anywhere}'
        'td{white-space:pre-wrap}tr{break-inside:avoid}h2{break-after:avoid}</style>'
        f"<h1>Incident report · {cell(case.key)}</h1><p>Generated {cell(report.generated_at)}</p>"
        + "".join(sections)
    )


def too_large():
    return ApplicationError("BUNDLE_LIMIT", "This media item exceeds the remaining bundle limit.", 413)


def read_local(path, limit):
    with Path(path).open("rb") as file:
        data = file.read(limit + 1)
    if len(data) > limit:
        raise too_large()
    return data


async def read_attachment(storage, row, limit):
    if row.byte_size > limit:
        raise too_large()
    response = await storage.serve(row.file_path, row.media_type)
    if isinstance(response, FileResponse):
        return await run_in_threadpool(read_local, response.path, limit)
    data = bytearray()
    async with aclosing(response.body_iterator) as chunks:
        async for chunk in chunks:
            if len(data) + len(chunk) > limit:
                raise too_large()
            data.extend(chunk)
    return data


async def bundle_media(session, storage, case, entry, limit):
    if entry.source == "marshal":
        row = await session.scalar(select(MarshalEvidence).join(Assignment).where(
            MarshalEvidence.id == entry.id, MarshalEvidence.assignment_id == entry.assignment_id,
            MarshalEvidence.property_id == case.property_id, Assignment.property_id == case.property_id,
            assignment_filter(case.source, case.source_id)))
        if row is None:
            raise ApplicationError("MEDIA_NOT_FOUND", "Evidence media is unavailable.", 404)
    else:
        incident, row = await CaseService(session).evidence_record(
            case.property_id, case.source, case.source_id, entry.id)
        if case.source == "camera":
            if evidence.frigate_snapshot(row, incident):
                frame_time = evidence.frigate_recording_frame(row, incident)
                if frame_time:
                    content = await evidence.frigate_recording_frame_bytes(row, incident, session, frame_time)
                    extension = ".png"
                else:
                    content = await evidence.frigate_snapshot_bytes(incident)
                    extension = ".jpg"
                if len(content) > limit:
                    raise too_large()
                return content, extension
            path = evidence.media_path(row.file_path)
            return await run_in_threadpool(read_local, path, limit), path.suffix.lower()
    extension = EXTENSIONS.get(row.media_type)
    if extension is None:
        raise ApplicationError("UNSUPPORTED_MEDIA", "This format cannot be exported.", 415)
    return await read_attachment(storage, row, limit), extension


async def media_bundle(session, storage, report):
    output = BytesIO()
    manifest = []
    remaining = BUNDLE_LIMIT
    deadline = asyncio.get_running_loop().time() + 30
    with ZipFile(output, "w") as archive:
        archive.writestr("report.json", report.model_dump_json(indent=2))
        archive.writestr("report.html", printable_report(report))
        for index, entry in enumerate(report.evidence):
            item = {"id": entry.id, "source": entry.source, "assignment_id": entry.assignment_id}
            if index >= BUNDLE_MEDIA_LIMIT or remaining <= 0:
                item["omitted"] = "BUNDLE_LIMIT"
            else:
                try:
                    async with asyncio.timeout_at(deadline):
                        data, ext = await bundle_media(session, storage, report.incident, entry, remaining)
                    name = f"media/{entry.source}-{entry.assignment_id or 0}-{entry.id}{ext}"
                    archive.writestr(name, data)
                    remaining -= len(data)
                    item["file"] = name
                except ApplicationError as error:
                    item["omitted"] = error.code
                except TimeoutError:
                    item["omitted"] = "BUNDLE_TIMEOUT"
                except OSError:
                    item["omitted"] = "MEDIA_UNAVAILABLE"
            manifest.append(item)
        archive.writestr("media-manifest.json", json.dumps(manifest, indent=2))
    return output.getvalue()
