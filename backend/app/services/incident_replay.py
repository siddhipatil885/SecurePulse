"""Compare camera rules using fresh engines and a bounded, read-only trace."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field

from app.security.config import SecurityConfig
from app.security.engine import SecurityEngine
from app.security.models import DetectionEvent, EventState


class ReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_id: int | None = Field(default=None, ge=1)
    confidence_threshold: float = Field(default=0.7, ge=0, le=1)
    multiple_person_threshold: int = Field(default=3, ge=2, le=20)


class ReplayDecision(BaseModel):
    event_type: str
    severity: str
    reason: str


class ReplayStep(BaseModel):
    timestamp: datetime
    object_id: str
    confidence: float
    baseline: list[ReplayDecision]
    proposed: list[ReplayDecision]


class ReplayResult(BaseModel):
    source: str
    truncated: bool
    skipped: int
    baseline_confidence_threshold: float
    baseline_multiple_person_threshold: int
    rows: list[ReplayStep]


def sample_detections() -> list[DetectionEvent]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [
        DetectionEvent(source="demo", source_event_id=f"person-{index}",
                       camera_id="example", object_id=f"person-{index}",
                       object_type="person", timestamp=start + timedelta(seconds=index),
                       confidence=confidence)
        for index, confidence in enumerate((0.55, 0.85, 0.95), start=1)
    ]


def compare_detections(
    detections: list[DetectionEvent], params: ReplayRequest, *, truncated: bool, skipped: int,
) -> ReplayResult:
    baseline = SecurityConfig()
    proposed = replace(baseline, confidence_threshold=params.confidence_threshold,
                       multiple_person_threshold=params.multiple_person_threshold)
    engines = [SecurityEngine(config) for config in (baseline, proposed)]
    active_tracks: list[dict[str, DetectionEvent]] = [{}, {}]
    rows = []

    for detection in sorted(detections, key=lambda item: item.timestamp):
        comparisons = []
        for engine, tracks in zip(engines, active_tracks):
            active_after = detection.timestamp - timedelta(seconds=30)
            for track_id in [key for key, item in tracks.items() if item.timestamp < active_after]:
                del tracks[track_id]
            if detection.event_state == EventState.END:
                tracks.pop(detection.object_id, None)
            elif detection.confidence >= engine.config.confidence_threshold:
                tracks[detection.object_id] = detection
            candidates = engine.evaluate(detection, active_detections=list(tracks.values()))
            comparisons.append([
                ReplayDecision(event_type=item.event_type.value, severity=item.severity.value, reason=item.reason)
                for item in candidates
            ])
        rows.append(ReplayStep(timestamp=detection.timestamp, object_id=detection.object_id,
                               confidence=detection.confidence, baseline=comparisons[0], proposed=comparisons[1]))

    return ReplayResult(
        source="sample" if params.camera_id is None else "camera", truncated=truncated,
        skipped=skipped, baseline_confidence_threshold=baseline.confidence_threshold,
        baseline_multiple_person_threshold=baseline.multiple_person_threshold, rows=rows,
    )
