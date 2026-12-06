"""Central Phase 4 detection-to-event workflow."""

import logging
import inspect
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.domain.events import DetectionEvent
from app.domain.operator_guidance import operator_guidance
from app.domain.security import SecurityContext, SecurityDecision
from app.domain.weapon_detection import WEAPON_EVENT_TYPES, classify_weapon_label
from app.integrations.security_engine import SecurityEngine, SecurityEngineError
from app.models.camera import Camera
from app.models.security_event import SecurityEvent
from app.models.alert import Alert
from app.models.track import Track
from app.models.evidence import Evidence
from app.models.operations import (AuditRecord, IncidentStatusHistory, NotificationOutbox,
    PropertyOperationsPolicy, SourceEventReceipt)
from app.repositories.cameras import CameraRepository
from app.repositories.events import EventRepository
from app.realtime.publisher import EventPublisher
from app.services.closure_report import CLOSURE_STATUSES, save_closure_report
from app.services.person_tracker import PersonTracker, TrackedPerson
from app.services.metadata_budget import compact_metadata, metadata_digest
from app.domain.snapshot_selection import FRIGATE_IDENTIFIER, recording_snapshot_reference, refresh_snapshot

logger = logging.getLogger(__name__)


class EventProcessingError(RuntimeError):
    """Base error for a detection that cannot be processed."""


class CameraNotFoundError(EventProcessingError):
    """Raised when a detection references an unknown Frigate camera."""


class CameraDisabledError(EventProcessingError):
    """Raised when a detection references a disabled camera."""


class SecurityEngineUnavailableError(EventProcessingError):
    """Raised when configured security-engine failure mode is REJECT."""


class SessionProtocol(Protocol):
    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


@dataclass(frozen=True)
class EventProcessResult:
    """Result of processing, including whether idempotency found an existing event."""

    event: SecurityEvent
    duplicate: bool


class EventProcessor:
    """Validate, map, deduplicate, and persist normalized detection events."""

    def __init__(
        self,
        session: AsyncSession | SessionProtocol,
        camera_repository: CameraRepository,
        event_repository: EventRepository,
        security_engine: SecurityEngine | None = None,
        security_engine_failure_mode: str = "STORE_UNCLASSIFIED",
        publisher: EventPublisher | None = None,
        event_cooldown_seconds: float = 30.0,
        person_tracker: PersonTracker | None = None,
        security_engine_supports_tracking: bool = False,
        alert_routing_destinations: tuple[str, ...] = (),
        property_alert_destinations: dict[int, tuple[str, ...]] | None = None,
        weapon_detection_enabled: bool = False,
        weapon_detection_labels: tuple[str, ...] = (),
        weapon_detection_min_confidence: float = 0.8,
        auto_dispatch_perimeter_incidents: bool = False,
    ) -> None:
        self.session = session
        self.camera_repository = camera_repository
        self.event_repository = event_repository
        self.security_engine = security_engine
        self.security_engine_failure_mode = security_engine_failure_mode
        self.publisher = publisher
        self.event_cooldown_seconds = event_cooldown_seconds
        self.person_tracker = person_tracker
        self.security_engine_supports_tracking = security_engine_supports_tracking
        self.alert_routing_destinations = alert_routing_destinations
        self.property_alert_destinations = property_alert_destinations
        self.weapon_detection_enabled = weapon_detection_enabled
        self.weapon_detection_labels = weapon_detection_labels
        self.weapon_detection_min_confidence = weapon_detection_min_confidence
        self.auto_dispatch_perimeter_incidents = auto_dispatch_perimeter_incidents

    async def process(self, detection: DetectionEvent) -> EventProcessResult:
        """Process one detection with an idempotent database transaction."""
        try:
            return await self._process(detection)
        except IntegrityError:
            await self.session.rollback()
            lifecycle, revision = self._receipt_identity(detection)
            receipt = await self.event_repository.get_receipt(
                source_system=detection.source,
                source_event_id=detection.source_event_id,
                event_phase=lifecycle,
                revision=revision,
            )
            if receipt is not None and receipt.security_event is not None:
                return EventProcessResult(event=receipt.security_event, duplicate=True)
            raise
        except Exception:
            await self.session.rollback()
            raise

    async def _process(self, detection: DetectionEvent) -> EventProcessResult:

        self._validate_detection(detection)
        camera = await self.camera_repository.get_by_frigate_name(detection.camera)
        if camera is None:
            raise CameraNotFoundError(f"Camera '{detection.camera}' does not exist")
        if not camera.enabled:
            raise CameraDisabledError(f"Camera '{detection.camera}' is disabled")

        lifecycle, revision = self._receipt_identity(detection)
        prior_receipt = await self.event_repository.get_receipt(
            source_system=detection.source,
            source_event_id=detection.source_event_id,
            event_phase=lifecycle,
            revision=revision,
        )
        if prior_receipt is not None:
            prior_event = getattr(prior_receipt, "security_event", None)
            if prior_event is None:
                prior_event = await self.event_repository.get_by_frigate_event_id(
                    detection.source_event_id
                )
            if prior_event is not None:
                return EventProcessResult(event=prior_event, duplicate=True)

        receipt = SourceEventReceipt(
            property_id=camera.property_id,
            camera_id=camera.id,
            source_system=detection.source,
            source_event_id=detection.source_event_id,
            event_phase=lifecycle,
            revision=revision,
            observed_at=detection.timestamp,
            # Receipt identity already records source/phase/revision. Keep a
            # checksum rather than copying raw camera metadata on every update.
            payload={"metadata_sha256": metadata_digest(detection.metadata), "object_type": detection.object_type},
        )

        # Frigate's event ID is its native object-track identifier. Project
        # every lifecycle update into a live anonymous track before deciding
        # whether the related security incident is new or a database update.
        track: TrackedPerson | None = None
        if self.person_tracker is not None:
            track = self.person_tracker.observe(detection, str(camera.id))
            if track is not None:
                await self._persist_track(track, camera.id)
            await self._publish_tracks(str(camera.id), camera.property_id)

        existing = await self.event_repository.get_by_frigate_event_id(
            detection.source_event_id
        )
        
        # If event already exists, it's an update or end
        if existing is not None:
            if (lifecycle == "update" and (
                self.security_engine is not None or self.weapon_detection_enabled
            )) or (lifecycle == "end" and self._get_weapon_decision(detection) is not None):
                decision = await self._get_security_decision(detection, camera, track)
                if decision is not None and decision.event_type != "DETECTION":
                    incident_key = self._incident_key(detection, decision, track)
                    incident = await self.event_repository.get_by_incident_key(
                        incident_key, for_update=True
                    )
                    was_created = incident is None
                    escalated = False
                    if incident is None:
                        incident = self._build_event(detection, camera, decision, track)
                        incident.incident_key = incident_key
                        await self.event_repository.create(incident)
                        await self._add_initial_incident_records(incident, detection, lifecycle, revision)
                        await self._maybe_correlate_weapon_and_perimeter(incident)
                        if incident.severity in {"HIGH", "CRITICAL"}:
                            await self._add(Alert(camera_id=incident.camera_id,
                                security_event_id=incident.id, severity=incident.severity,
                                status="ACTIVE"))
                    else:
                        escalated = await self._apply_correlated_decision(
                            incident, detection, decision, track
                        )
                        await self._auto_dispatch_perimeter(incident)
                    receipt.security_event = incident
                    await self.event_repository.create_receipt(receipt)
                    await self._persist_available_evidence(incident, detection, track)
                    if escalated or (was_created and self._needs_entry_snapshot(decision)):
                        await self._persist_incident_frame(incident, detection, camera,
                            reason="severity_increase" if escalated else "perimeter_incident_opened")
                    await self.session.commit()
                    if (was_created or escalated) and self.publisher is not None:
                        try:
                            await self.publisher.publish(incident)
                        except Exception:
                            logger.exception("Failed to publish committed incident escalation")
                    return EventProcessResult(event=incident, duplicate=not was_created and not escalated)
            if lifecycle in {"update", "end"}:
                previous_status = existing.status
                existing.object_type = detection.object_type
                existing.confidence = (max(existing.confidence, detection.confidence)
                                       if existing.event_type in WEAPON_EVENT_TYPES
                                       else detection.confidence)
                existing.event_metadata = compact_metadata({
                    **(existing.event_metadata or {}),
                    **detection.metadata,
                    **self._track_metadata(track),
                })

                # A source track ending is not an operator resolution of a firearm alert.
                if lifecycle == "end":
                    if (existing.status in {"OPEN", "UNCLASSIFIED"}
                            and existing.event_type not in WEAPON_EVENT_TYPES):
                        existing.status = "CLOSED"
                    end_time = self._parse_event_timestamp(
                        detection.metadata.get("end_time")
                    )
                    if end_time is not None:
                        existing.timestamp = end_time

                receipt.security_event = existing
                await self.event_repository.create_receipt(receipt)
                await self._persist_available_evidence(existing, detection, track)
                if existing.status != previous_status:
                    await self._add(
                        IncidentStatusHistory(
                            security_event_id=existing.id,
                            previous_status=previous_status,
                            new_status=existing.status,
                            actor_subject="system:ingestion",
                            reason=f"Source lifecycle phase {lifecycle}",
                            correlation_id=self._correlation_id(detection, lifecycle, revision),
                        )
                    )
                    if existing.status in CLOSURE_STATUSES:
                        await save_closure_report(self.session, existing.property_id, "camera", existing.id)

                try:
                    await self.session.commit()
                    logger.info(
                        "EVENT_UPDATED",
                        extra={
                            "event_lifecycle": "EVENT_UPDATED",
                            "source_event_id": detection.source_event_id,
                            "lifecycle": lifecycle,
                        },
                    )
                except IntegrityError:
                    # The outer boundary resolves the exact winning receipt.
                    raise
                except Exception:
                    await self.session.rollback()
                    raise

                if self.publisher is not None:
                    try:
                        await self.publisher.publish(existing)
                    except Exception:
                        logger.exception("Failed to publish updated security event")
            else:
                receipt.security_event = existing
                await self.event_repository.create_receipt(receipt)
                await self.session.commit()
                logger.debug(
                    "EVENT_DEDUPLICATED",
                    extra={
                        "event_lifecycle": "EVENT_DEDUPLICATED",
                        "source_event_id": detection.source_event_id,
                        "lifecycle": lifecycle,
                    },
                )
            return EventProcessResult(event=existing, duplicate=True)

        # NEW event - create it
        decision = await self._get_security_decision(detection, camera, track)
        event = self._build_event(detection, camera, decision, track)
        if decision is not None:
            event.incident_key = self._incident_key(detection, decision, track)
        try:
            await self.event_repository.create(event)
            receipt.security_event = event
            await self.event_repository.create_receipt(receipt)
            await self._add_initial_incident_records(event, detection, lifecycle, revision)
            await self._maybe_correlate_weapon_and_perimeter(event)
            await self._persist_available_evidence(event, detection, track)
            if decision is not None and self._needs_entry_snapshot(decision):
                await self._persist_incident_frame(event, detection, camera, reason="perimeter_incident_opened")
            if event.severity in {"HIGH", "CRITICAL"}:
                await self._add(
                    Alert(
                        camera_id=event.camera_id,
                        security_event_id=event.id,
                        severity=event.severity,
                        status="ACTIVE",
                    )
                )
            await self.session.commit()
        except IntegrityError:
            # Do not hide unrelated constraint failures as successful replays.
            raise
        except Exception:
            await self.session.rollback()
            raise

        if self.publisher is not None:
            try:
                await self.publisher.publish(event)
            except Exception:
                logger.exception("Failed to publish committed security event")

        logger.info(
            "EVENT_CREATED",
            extra={
                "event_lifecycle": "EVENT_CREATED",
                "source_event_id": detection.source_event_id,
                "camera_id": camera.id,
            },
        )
        return EventProcessResult(event=event, duplicate=False)

    async def _persist_available_evidence(self, event, detection, track) -> None:
        available = [kind for kind, flag in (("SNAPSHOT", "has_snapshot"), ("CLIP", "has_clip"))
                     if detection.metadata.get(flag)]
        if not available:
            return
        existing_types = await self.event_repository.evidence_types(event.id)
        for kind in available:
            if kind not in existing_types:
                evidence = Evidence(event_id=event.id, type=kind,
                    file_path=f"frigate://events/{detection.source_event_id}/{kind.lower()}",
                    timestamp=detection.timestamp, evidence_metadata={
                        "bounding_box": track.bbox if track else None,
                        "face_visible": track.face_visible if track else None,
                    })
                if kind == "SNAPSHOT":
                    refresh_snapshot(evidence, detection, event)
                await self._add(evidence)
            elif kind == "SNAPSHOT":
                # The incident row is already locked by ingestion. Updating a
                # persistent slot also deduplicates across process restarts.
                evidence = await self.session.scalar(select(Evidence).where(
                    Evidence.event_id == event.id, Evidence.type == "SNAPSHOT",
                    (Evidence.file_path == f"frigate://events/{detection.source_event_id}/snapshot")
                    | Evidence.file_path.startswith("/api/v1/frigate/cameras/"),
                ).order_by(Evidence.id).limit(1))
                if isinstance(evidence, Evidence):
                    refresh_snapshot(evidence, detection, event)

    @staticmethod
    def _needs_entry_snapshot(decision: SecurityDecision) -> bool:
        return decision.event_type in {"ZONE_ENTRY", "LINE_CROSSING", "INTRUSION", "LOITERING"}

    async def _persist_incident_frame(self, event, detection, camera, *, reason: str) -> None:
        if (detection.source != "frigate" or detection.object_type != "person"
                or not FRIGATE_IDENTIFIER.fullmatch(camera.frigate_camera_name or "")):
            return
        frame_time = detection.metadata.get("frame_time")
        reference = recording_snapshot_reference(detection.source_event_id, frame_time)
        if reference is None:
            return
        # Do not use start_time as a substitute for the current frame. Frigate
        # keeps reporting the same start_time throughout a tracked visit.
        if frame_time < detection.timestamp.timestamp():
            return
        if await self.session.scalar(select(Evidence.id).where(
            Evidence.event_id == event.id, Evidence.file_path == reference
        ).limit(1)) is None:
            await self._add(Evidence(event_id=event.id, type="SNAPSHOT", file_path=reference,
                timestamp=datetime.fromtimestamp(frame_time, tz=timezone.utc), evidence_metadata={
                    "selection_policy": "frigate_recorded_incident_frame",
                    "reason": reason,
                    "frigate_camera_name": camera.frigate_camera_name,
                    "severity": event.severity,
                }))

    async def _persist_track(self, track: TrackedPerson, camera_id: int) -> None:
        """Upsert the anonymous live projection without storing biometric data."""
        statement = select(Track).where(Track.track_id == track.track_id)
        persisted = await self.session.scalar(statement)
        values = {
            "camera_id": camera_id,
            "source_event_id": track.source_event_id,
            "first_seen": track.first_seen,
            "last_seen": track.last_seen,
            "state": track.state,
            "confidence": track.confidence,
            "bounding_box": track.bbox,
            "frame_width": track.frame_width,
            "frame_height": track.frame_height,
            "face_visible": track.face_visible,
        }
        if persisted is None:
            await self._add(Track(track_id=track.track_id, **values))
        else:
            for key, value in values.items():
                setattr(persisted, key, value)

    async def _add(self, entity: object) -> None:
        """Support SQLAlchemy sessions and lightweight async test doubles."""
        result = self.session.add(entity)  # type: ignore[attr-defined]
        if inspect.isawaitable(result):
            await result

    async def _add_initial_incident_records(
        self,
        event: SecurityEvent,
        detection: DetectionEvent,
        lifecycle: str,
        revision: str,
    ) -> None:
        correlation_id = self._correlation_id(detection, lifecycle, revision)
        guidance = operator_guidance(event.severity)
        await self._add(
            IncidentStatusHistory(
                security_event_id=event.id,
                previous_status=None,
                new_status=event.status,
                actor_subject="system:ingestion",
                reason=event.reason or "Detection ingested",
                correlation_id=correlation_id,
            )
        )
        if event.status == "OPEN":
            incident_key = event.incident_key or detection.source_event_id
            dedupe_hash = hashlib.sha256(incident_key.encode()).hexdigest()
            await self._add(
                NotificationOutbox(
                    property_id=event.property_id,
                    security_event_id=event.id,
                    kind="INCIDENT_OPENED",
                    dedupe_key=f"incident:{dedupe_hash}:opened",
                    status="PENDING",
                    payload={
                        "camera_id": event.camera_id,
                        "severity": event.severity,
                        "event_type": event.event_type,
                        "priority": guidance.priority,
                        "recommended_action": guidance.recommended_action,
                    },
                )
            )
            if event.severity in {"HIGH", "CRITICAL"}:
                await self._queue_external_alerts(event)
            await self._auto_dispatch_perimeter(event)

    async def _maybe_correlate_weapon_and_perimeter(self, event: SecurityEvent) -> None:
        """Correlate weapon and perimeter events on the same camera within 30 seconds."""
        if self.session is None or not hasattr(self.session, "scalars"):
            return
        weapon_types = {"WEAPON_DETECTED", "PISTOL_DETECTED", "KNIFE_DETECTED"}
        perimeter_types = {"ZONE_ENTRY", "REPEATED_APPROACH", "LOITERING"}
        if event.event_type in weapon_types:
            target_types = perimeter_types
        elif event.event_type in perimeter_types:
            target_types = weapon_types
        else:
            return
        window_start = event.timestamp - timedelta(seconds=30)
        try:
            recent_matches = list(await self.session.scalars(
                select(SecurityEvent)
                .where(
                    SecurityEvent.camera_id == event.camera_id,
                    SecurityEvent.timestamp >= window_start,
                    SecurityEvent.event_type.in_(target_types | {"CORRELATED_SECURITY_INCIDENT"}),
                )
                .order_by(SecurityEvent.timestamp.desc())
            ))
        except Exception:
            return
        if any(getattr(row, "event_type", None) == "CORRELATED_SECURITY_INCIDENT" for row in recent_matches):
            return
        counterpart = next((row for row in recent_matches if getattr(row, "id", None) != event.id), None)
        if counterpart is None:
            return
        weapon_ev = event if event.event_type in weapon_types else counterpart
        perim_ev = counterpart if event.event_type in weapon_types else event
        correlated = SecurityEvent(
            camera_id=event.camera_id,
            property_id=event.property_id,
            event_type="CORRELATED_SECURITY_INCIDENT",
            object_type=weapon_ev.object_type,
            confidence=weapon_ev.confidence,
            timestamp=event.timestamp,
            severity="CRITICAL",
            status="OPEN",
            score=max(90, event.score, counterpart.score),
            zone=perim_ev.zone,
            reason="Weapon detected in proximity to restricted perimeter event; immediate operator review required.",
            event_metadata=compact_metadata({
                "correlated_event_ids": [perim_ev.id, weapon_ev.id],
                "weapon_label": weapon_ev.object_type,
                "weapon_confidence": weapon_ev.confidence,
                "zone": perim_ev.zone,
                "source_model": (weapon_ev.event_metadata or {}).get("source_model", "weapon_detector"),
                "requires_human_review": True,
            }),
        )
        await self._add(correlated)
        await self._add(Alert(
            camera_id=event.camera_id,
            security_event_id=correlated.id,
            severity="CRITICAL",
            status="ACTIVE",
        ))

    async def _auto_dispatch_perimeter(self, event: SecurityEvent) -> None:
        """Apply camera dispatch policy and create at most one offer per incident."""
        policy = await self.session.get(PropertyOperationsPolicy, event.property_id)
        ranks = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
        if isinstance(policy, PropertyOperationsPolicy):
            # A property policy owns camera dispatch for that property.
            if (not policy.camera_auto_dispatch_enabled
                    or ranks.get(event.severity, 0) < ranks.get(policy.camera_auto_dispatch_min_severity, 3)):
                return
            from app.models.tenancy import Property

            property_record = await self.session.get(Property, event.property_id)
            if property_record is None or property_record.latitude is None or property_record.longitude is None:
                logger.warning("Camera auto-dispatch skipped because property coordinates are missing",
                               extra={"incident_id": event.id, "property_id": event.property_id})
                return
            required_capabilities = set(policy.camera_auto_dispatch_required_capabilities or [])
            actor = "system:camera-auto-dispatch"
        else:
            if (not self.auto_dispatch_perimeter_incidents
                    or event.severity not in {"HIGH", "CRITICAL"}
                    or event.event_type not in {"ZONE_ENTRY", "LOITERING", "REPEATED_APPROACH", "MULTIPLE_PERSONS"}):
                return
            required_capabilities = None
            actor = "system:perimeter_dispatch"

        from app.services.dispatch_service import DispatchService

        request_key = hashlib.sha256((event.incident_key or f"perimeter:{event.id}").encode()).hexdigest()[:40]
        try:
            async with self.session.begin_nested():
                await DispatchService(self.session).dispatch_next(
                    incident_id=event.id,
                    property_id=event.property_id,
                    expires_in_seconds=300,
                    actor_subject=actor,
                    correlation_id=f"perimeter-dispatch:{request_key}",
                    required_capabilities=required_capabilities,
                    request_key=request_key,
                )
        except Exception:
            logger.exception("Automatic camera dispatch failed", extra={
                "security_event_id": event.id, "property_id": event.property_id,
            })

    async def _queue_external_alerts(self, event):
        incident_key = event.incident_key or str(event.id)
        guidance = operator_guidance(event.severity)
        policy = await self.session.get(PropertyOperationsPolicy, event.property_id)
        if isinstance(policy, PropertyOperationsPolicy):
            ranks = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
            destinations = tuple(
                destination
                for threshold, configured in (policy.severity_routes or {}).items()
                if ranks.get(threshold, 99) <= ranks.get(event.severity, 0)
                for destination in configured
            )
        elif self.property_alert_destinations is not None:
            destinations = self.property_alert_destinations.get(event.property_id, ())
        else:
            destinations = self.alert_routing_destinations
        for destination in dict.fromkeys(destinations):
            digest = hashlib.sha256(f"{incident_key}:{destination}".encode()).hexdigest()
            key = f"incident:{digest}:external"
            if await self.session.scalar(select(NotificationOutbox.id).where(NotificationOutbox.dedupe_key == key)) is not None:
                continue
            await self._add(NotificationOutbox(property_id=event.property_id, security_event_id=event.id,
                kind='INCIDENT_EXTERNAL_ALERT', destination=destination, dedupe_key=key, status='PENDING',
                payload={'incident_id': event.id, 'camera_id': event.camera_id, 'severity': event.severity,
                         'event_type': event.event_type, 'reason': event.reason,
                         'priority': guidance.priority,
                         'recommended_action': guidance.recommended_action}))

    async def _apply_correlated_decision(
        self,
        incident: SecurityEvent,
        detection: DetectionEvent,
        decision: SecurityDecision,
        track: TrackedPerson | None,
    ) -> bool:
        """Update evidence and emit one audited notification for severity increases."""
        ranked = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
        incident.confidence = max(incident.confidence, detection.confidence)
        incident.event_metadata = {
            **(incident.event_metadata or {}),
            **detection.metadata,
            **self._track_metadata(track),
            "security_decision": decision.model_dump(mode="json"),
        }
        if ranked.get(decision.severity, 0) <= ranked.get(incident.severity, 0):
            return False

        previous_severity = incident.severity
        previous_event_type = incident.event_type
        incident.severity = decision.severity
        incident.event_type = decision.event_type
        incident.score = decision.score
        incident.reason = decision.reason
        guidance = operator_guidance(incident.severity)
        correlation_id = self._correlation_id(
            detection, "severity_escalation", str(decision.metadata.get("policy_version", "0"))
        )
        await self._add(AuditRecord(property_id=incident.property_id,
            actor_subject="system:security_engine", action="INCIDENT_SEVERITY_ESCALATED",
            resource_type="security_event", resource_id=str(incident.id),
            correlation_id=correlation_id,
            details={"previous_severity": previous_severity,
                     "new_severity": decision.severity,
                     "previous_event_type": previous_event_type,
                     "new_event_type": decision.event_type, "reason": decision.reason,
                     "priority": guidance.priority,
                     "recommended_action": guidance.recommended_action,
                     "policy_version": decision.metadata.get("policy_version")}))
        digest = hashlib.sha256((incident.incident_key or str(incident.id)).encode()).hexdigest()
        await self._add(NotificationOutbox(property_id=incident.property_id,
            security_event_id=incident.id, kind="INCIDENT_SEVERITY_ESCALATED",
            destination=f"property:{incident.property_id}:dispatchers",
            dedupe_key=f"incident:{digest}:severity:{decision.severity}", status="PENDING",
            payload={"incident_id": incident.id, "previous_severity": previous_severity,
                     "severity": decision.severity, "event_type": decision.event_type,
                     "reason": decision.reason,
                     "priority": guidance.priority,
                     "recommended_action": guidance.recommended_action,
                     "policy_version": decision.metadata.get("policy_version")}))
        if incident.severity in {"HIGH", "CRITICAL"}:
            if previous_severity not in {'HIGH', 'CRITICAL'}:
                await self._queue_external_alerts(incident)
            await self._add(Alert(camera_id=incident.camera_id,
                security_event_id=incident.id, severity=incident.severity, status="ACTIVE"))
        return True

    @staticmethod
    def _receipt_identity(detection: DetectionEvent) -> tuple[str, str]:
        """Use the same normalized identity for receipt writes and race recovery."""
        lifecycle = str(detection.metadata.get("lifecycle") or "new")
        raw = detection.metadata.get("revision", "0")
        revision = str(raw) if isinstance(raw, (str, int)) and not isinstance(raw, bool) else "0"
        return lifecycle, revision

    @staticmethod
    def _correlation_id(detection: DetectionEvent, lifecycle: str, revision: str) -> str:
        return f"{detection.source}:{detection.source_event_id}:{lifecycle}:{revision}"

    async def publish_expired_tracks(self, camera_ids: set[str]) -> None:
        """Emit camera snapshots after the track-expiry housekeeping task."""
        for camera_id in camera_ids:
            await self._publish_tracks(camera_id)

    async def _publish_tracks(self, camera_id: str, property_id: int | None = None) -> None:
        if self.person_tracker is None or self.publisher is None:
            return
        await self.publisher.publish_tracks(
            camera_id,
            self.person_tracker.tracks_for_camera(camera_id, include_lost=False),
            property_id,
        )

    @staticmethod
    def _parse_event_timestamp(value: object) -> datetime | None:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc)
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        return None

    @staticmethod
    def _validate_detection(detection: DetectionEvent) -> None:
        if detection.source not in {"frigate", "weapon_detector"}:
            raise EventProcessingError("Only Frigate and weapon_detector detections are supported")
        if not detection.camera.strip() or not detection.object_type.strip():
            raise EventProcessingError("Detection camera and object type are required")

    def _get_weapon_decision(self, detection: DetectionEvent) -> SecurityDecision | None:
        metadata = getattr(detection, "metadata", None) or {}
        source = getattr(detection, "source", "frigate")
        source_model = str(metadata.get("source_model") or source)
        return classify_weapon_label(
            detection.object_type, detection.confidence,
            enabled=self.weapon_detection_enabled,
            labels=self.weapon_detection_labels,
            minimum_confidence=self.weapon_detection_min_confidence,
            source_model=source_model,
        )

    async def _get_security_decision(
        self, detection: DetectionEvent, camera: Camera, track: TrackedPerson | None
    ) -> SecurityDecision | None:
        weapon_decision = self._get_weapon_decision(detection)
        if weapon_decision is not None:
            return weapon_decision
        if self.security_engine is None:
            return None
        try:
            context = {
                "camera_id": camera.id,
                "object_type": detection.object_type,
                "confidence": detection.confidence,
                "timestamp": detection.timestamp,
                "zone": self._zone_from_metadata(detection),
                "evidence_refs": self._evidence_refs(detection),
            }
            # Existing separately deployed engines may reject unknown JSON
            # fields.  Keep their contract stable until they opt into the
            # anonymous tracking extension explicitly.
            if self.security_engine_supports_tracking:
                context.update(
                    track_id=track.track_id if track else None,
                    bounding_box=track.bbox if track else None,
                    frame_width=track.frame_width if track else None,
                    frame_height=track.frame_height if track else None,
                    active_person_count=(
                        len(self.person_tracker.tracks_for_camera(str(camera.id)))
                        if self.person_tracker else None
                    ),
                )
            security_context = SecurityContext(**context)
            from app.integrations.local_security_engine import LocalSecurityEngine
            if isinstance(self.security_engine, LocalSecurityEngine):
                zones = await self.camera_repository.get_active_perimeter_zones(camera.id)
                active_tracks = (self.person_tracker.tracks_for_camera(str(camera.id), include_lost=False)
                                 if self.person_tracker is not None else [])
                return await self.security_engine.evaluate_with_zones(security_context, zones, active_tracks)
            return await self.security_engine.evaluate(security_context)
        except SecurityEngineError as error:
            logger.error(
                "Security engine failure",
                extra={"source_event_id": detection.source_event_id, "error": str(error)},
            )
            if self.security_engine_failure_mode == "REJECT":
                raise SecurityEngineUnavailableError(
                    "Security engine unavailable; event was not stored"
                ) from error
            return None

    @classmethod
    def _build_event(
        cls,
        detection: DetectionEvent,
        camera: Camera,
        decision: SecurityDecision | None,
        track: TrackedPerson | None,
    ) -> SecurityEvent:
        event_metadata = dict(detection.metadata)
        event_metadata.update(cls._track_metadata(track))
        if decision is not None:
            event_metadata["security_decision"] = decision.model_dump(mode="json")
        zones = detection.metadata.get("zones")
        zone = decision.metadata.get("zone_id") if decision is not None else None
        if not isinstance(zone, str):
            zone = zones[0] if isinstance(zones, list) and zones and isinstance(zones[0], str) else None
        return SecurityEvent(
            property_id=camera.property_id,
            camera_id=camera.id,
            event_type=decision.event_type if decision else "DETECTION",
            object_type=detection.object_type,
            confidence=detection.confidence,
            timestamp=detection.timestamp,
            severity=decision.severity if decision else "UNCLASSIFIED",
            status="OPEN" if decision else "UNCLASSIFIED",
            score=decision.score if decision else None,
            zone=zone,
            frigate_event_id=detection.source_event_id,
            reason=decision.reason if decision else None,
            event_metadata=compact_metadata(event_metadata),
        )

    @staticmethod
    def _track_metadata(track: TrackedPerson | None) -> dict[str, object]:
        if track is None:
            return {}
        return {
            "track_id": track.track_id,
            "tracking_state": track.state,
            "bounding_box_normalized": track.bbox,
            "face_visible": track.face_visible,
        }

    @staticmethod
    def _incident_key(
        detection: DetectionEvent,
        decision: SecurityDecision,
        track: TrackedPerson | None,
    ) -> str:
        # Frigate's event id scopes one source activity across update frames.
        # Zone events share a key so loitering can raise the same incident's
        # severity; no physical-person identity is inferred.
        zone_id = decision.metadata.get("zone_id") or EventProcessor._zone_from_metadata(detection)
        policy_scope = f"zone:{zone_id}" if zone_id else f"type:{decision.event_type}"
        return f"{detection.source}:{detection.source_event_id}:{policy_scope}"

    @staticmethod
    def _zone_from_metadata(detection: DetectionEvent) -> str | None:
        zones = detection.metadata.get("zones")
        return zones[0] if isinstance(zones, list) and zones and isinstance(zones[0], str) else None

    @staticmethod
    def _evidence_refs(detection: DetectionEvent) -> list[str]:
        raw = detection.metadata.get("evidence_refs", [])
        references = [value for value in raw if isinstance(value, str)] if isinstance(raw, list) else []
        if detection.metadata.get("has_snapshot"):
            references.append(f"frigate:{detection.source_event_id}:snapshot")
        if detection.metadata.get("has_clip"):
            references.append(f"frigate:{detection.source_event_id}:clip")
        return list(dict.fromkeys(references))[:20]