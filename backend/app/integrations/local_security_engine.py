"""Adapter that exposes the in-process security rules through the async contract."""

from __future__ import annotations

from app.domain.security import SecurityContext, SecurityDecision
from app.security.engine import SecurityEngine as RuleEngine
from app.security.models import (BoundingBox, DetectionEvent, EventState,
    OperatingWindow, Point, Severity, Zone)
from app.security.severity.resolver import SeverityResolver
from app.security.zones.geometry import is_point_inside_polygon


class LocalSecurityEngine:
    """Run the shared rule engine without requiring a second HTTP service."""

    def __init__(self, engine: RuleEngine | None = None) -> None:
        self.engine = engine or RuleEngine()

    async def evaluate_with_zones(self, context: SecurityContext, rows: list,
                                  active_tracks: list[dict] | None = None) -> SecurityDecision:
        """Evaluate using persisted normalized zones for this camera only."""
        if not rows:
            return await self.evaluate(context)
        width, height = context.frame_width, context.frame_height
        if not width or not height:
            return self._informational(context, "Frame dimensions are required to evaluate perimeter zones")
        zones: list[Zone] = []
        for row in rows:
            policy = row.policy if isinstance(row.policy, dict) else {}
            points = row.coordinates if isinstance(row.coordinates, list) else []
            try:
                polygon = [Point(x=float(point[0]) * width, y=float(point[1]) * height)
                           for point in points if isinstance(point, (list, tuple)) and len(point) == 2]
                windows = [OperatingWindow.model_validate(item)
                           for item in policy.get("restricted_hours", [])]
                zone = Zone(
                    id=row.external_id, name=row.name, camera_id=str(context.camera_id),
                    polygon=polygon, enabled=bool(row.active),
                    severity=Severity(policy.get("base_severity", "MEDIUM")),
                    sensitivity=policy.get("sensitivity", 3),
                    high_security=bool(policy.get("high_security", False)),
                    minimum_confidence=policy.get("minimum_confidence", 0.5),
                    minimum_dwell_seconds=policy.get("minimum_dwell_seconds", 0),
                    repeated_approach_threshold=policy.get("repeated_approach_threshold", 3),
                    repeated_approach_window_seconds=policy.get("repeated_approach_window_seconds", 600),
                    restricted_hours=windows, timezone=policy.get("timezone", "Asia/Kolkata"),
                    frame_width=width, frame_height=height,
                )
            except (TypeError, ValueError, IndexError):
                continue
            zones.append(zone)

        detections = [self._track_detection(context, item) for item in (active_tracks or [])]
        detections = [item for item in detections if item is not None]
        current = self._detection(context)
        detections = [item for item in detections if item.object_id != current.object_id] + [current]
        candidates = self.engine.evaluate(current, active_detections=detections,
                                          current_time=context.timestamp, zones=zones)
        actionable = [candidate for candidate in candidates
                      if candidate.event_type.value != "PERSON_DETECTED"]
        if not actionable:
            return self._informational(context)

        enriched: list[tuple[int, object, str]] = []
        for candidate in actionable:
            zone = next((item for item in zones if item.id == candidate.zone_id), None)
            if zone is None:
                # Camera-wide people counts must not turn people outside the
                # configured perimeter into a perimeter incident.
                if candidate.event_type.value != "MULTIPLE_PERSONS" or current.bbox is None:
                    continue
                zone = next((item for item in zones if item.enabled
                    and item.is_restricted_at(context.timestamp)
                    and current.confidence >= item.minimum_confidence
                    and is_point_inside_polygon(current.bbox.bottom_center(), item.polygon)
                    and self._people_in_zone(item, detections) >= self.engine.config.multiple_person_threshold), None)
                if zone is None:
                    continue
                candidate = candidate.model_copy(update={"zone_id": zone.id})
            people_in_zone = self._people_in_zone(zone, detections)
            loitering_seconds = float(candidate.metadata.get("duration_seconds", 0))
            repeated_approaches = int(candidate.metadata.get("repeated_approaches", 0))
            after_hours = bool(zone.restricted_hours and zone.is_restricted_at(context.timestamp))
            boundary_crossing = candidate.event_type.value in {"ZONE_ENTRY", "LINE_CROSSING"}
            severity, score = SeverityResolver.classify_perimeter(
                sensitivity=zone.sensitivity, confidence=context.confidence,
                boundary_crossing=boundary_crossing, loitering_seconds=loitering_seconds,
                after_hours=after_hours, people_in_zone=people_in_zone,
                high_security=zone.high_security,
                repeated_approaches=repeated_approaches,
            )
            enriched.append((score, candidate, severity.value))

        if not enriched:
            return self._informational(context)
        score, candidate, severity = max(enriched, key=lambda item: item[0])
        return SecurityDecision(event_type=candidate.event_type.value, score=score,
            severity=severity, reason=candidate.reason,
            metadata={**candidate.metadata, "track_id": candidate.track_id,
                "zone_id": candidate.zone_id, "tripwire_id": candidate.tripwire_id,
                "policy_version": candidate.policy_version,
                "evidence_refs": candidate.evidence_refs,
                "severity_factors": {"confidence": context.confidence,
                    "zone_sensitivity": next((z.sensitivity for z in zones if z.id == candidate.zone_id), None),
                    "boundary_crossing": candidate.event_type.value in {"ZONE_ENTRY", "LINE_CROSSING"},
                    "loitering_seconds": float(candidate.metadata.get("duration_seconds", 0)),
                    "repeated_approaches": int(candidate.metadata.get("repeated_approaches", 0)),
                    "after_hours": next((bool(z.restricted_hours and z.is_restricted_at(context.timestamp))
                                          for z in zones if z.id == candidate.zone_id), False),
                    "people_in_zone": next((self._people_in_zone(z, detections)
                        for z in zones if z.id == candidate.zone_id), 0)}})

    @staticmethod
    def _people_in_zone(zone: Zone, detections: list[DetectionEvent]) -> int:
        return sum(1 for item in detections if item.object_type == "person"
            and item.camera_id == zone.camera_id and item.bbox
            and item.confidence >= zone.minimum_confidence
            and is_point_inside_polygon(item.bbox.bottom_center(), zone.polygon))

    async def evaluate(self, context: SecurityContext) -> SecurityDecision:
        detection = self._detection(context)
        candidates = self.engine.evaluate(detection, current_time=context.timestamp)
        if not candidates:
            return self._informational(context)
        actionable = [candidate for candidate in candidates
                      if candidate.event_type.value != "PERSON_DETECTED"]
        if not actionable:
            return self._informational(context, "Informational person detection; no security policy triggered")
        candidate = max(actionable, key=lambda item: self._score(item.severity.value))
        return SecurityDecision(
            event_type=candidate.event_type.value,
            score=self._score(candidate.severity.value),
            severity=candidate.severity.value,
            reason=candidate.reason,
            metadata={**candidate.metadata, "track_id": candidate.track_id,
                "zone_id": candidate.zone_id, "tripwire_id": candidate.tripwire_id,
                "policy_version": candidate.policy_version,
                "evidence_refs": candidate.evidence_refs},
        )

    @classmethod
    def _detection(cls, context: SecurityContext) -> DetectionEvent:
        track_id = context.track_id or f"object_{context.camera_id}"
        return DetectionEvent(
            source="frigate",
            source_event_id=track_id,
            camera_id=str(context.camera_id),
            object_id=track_id,
            track_id=context.track_id,
            object_type=context.object_type,
            confidence=context.confidence,
            timestamp=context.timestamp,
            bbox=cls._bbox(
                context.bounding_box, context.frame_width, context.frame_height
            ),
            frame_width=context.frame_width,
            frame_height=context.frame_height,
            event_state=EventState.UPDATE,
            metadata={
                "active_person_count": context.active_person_count,
                "evidence_refs": context.evidence_refs,
            },
        )

    def _informational(self, context: SecurityContext, reason: str | None = None) -> SecurityDecision:
        return SecurityDecision(event_type="DETECTION", score=0, severity="INFO", reason=reason,
            metadata={"policy_version": self.engine.config.policy_version,
                      "evidence_refs": context.evidence_refs})

    @classmethod
    def _track_detection(cls, context: SecurityContext, item: dict) -> DetectionEvent | None:
        bbox = item.get("bounding_box")
        if not isinstance(bbox, dict):
            return None
        try:
            x, y, width, height = (float(bbox[key]) for key in ("x", "y", "width", "height"))
            frame_width = int(item.get("frame_width") or context.frame_width or 0)
            frame_height = int(item.get("frame_height") or context.frame_height or 0)
            if not frame_width or not frame_height:
                return None
            if max(x, y, width, height) <= 1:
                x, width, y, height = x * frame_width, width * frame_width, y * frame_height, height * frame_height
            return DetectionEvent(source="frigate", source_event_id=str(item.get("source_event_id", "active")),
                camera_id=str(context.camera_id), object_id=str(item.get("track_id", "active")),
                track_id=str(item.get("track_id", "active")), object_type="person",
                confidence=float(item.get("confidence", 0.5)), timestamp=context.timestamp,
                bbox=BoundingBox(x1=x, y1=y, x2=x + width, y2=y + height),
                frame_width=frame_width, frame_height=frame_height, event_state=EventState.UPDATE)
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _bbox(
        value: dict[str, float] | None,
        frame_width: int | None,
        frame_height: int | None,
    ) -> BoundingBox | None:
        if value is None:
            return None
        x = value.get("x", 0.0)
        y = value.get("y", 0.0)
        width = value.get("width", 0.0)
        height = value.get("height", 0.0)
        # PersonTracker emits normalized coordinates for the UI.  Security
        # zones and tripwires are intentionally configured in source-frame
        # pixels, so restore that coordinate system before rule evaluation.
        if frame_width and frame_height and all(
            0.0 <= coordinate <= 1.0 for coordinate in (x, y, width, height)
        ):
            x *= frame_width
            y *= frame_height
            width *= frame_width
            height *= frame_height
        return BoundingBox(
            x1=x,
            y1=y,
            x2=x + width,
            y2=y + height,
        )

    @staticmethod
    def _score(severity: str) -> int:
        return {"INFO": 20, "LOW": 35, "MEDIUM": 55, "HIGH": 75, "CRITICAL": 95}.get(
            severity, 0
        )
