from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.domain.security import SecurityContext
from app.integrations.local_security_engine import LocalSecurityEngine
from app.security.severity.resolver import SeverityResolver


def context(track_id: str, *, x: float, y: float, width: float = 0.1,
            height: float = 0.2, confidence: float = 0.8,
            second: int = 0) -> SecurityContext:
    return SecurityContext(
        camera_id=1, object_type="person", confidence=confidence,
        timestamp=datetime(2026, 12, 5, 12, 0, second, tzinfo=timezone.utc),
        track_id=track_id, bounding_box={"x": x, "y": y, "width": width, "height": height},
        frame_width=1000, frame_height=500, active_person_count=1,
    )


def zone(*, sensitivity: int = 3, high_security: bool = False):
    return SimpleNamespace(
        external_id="demo-restricted", name="Demo restricted zone", active=True,
        coordinates=[[0.5, 0.4], [0.9, 0.4], [0.9, 0.95], [0.5, 0.95]],
        policy={"sensitivity": sensitivity, "high_security": high_security,
                "minimum_confidence": 0.5, "minimum_dwell_seconds": 0,
                "restricted_hours": [], "timezone": "Asia/Kolkata"},
    )


@pytest.mark.asyncio
async def test_one_camera_track_inside_configured_zone_becomes_high_incident():
    decision = await LocalSecurityEngine().evaluate_with_zones(
        context("inside", x=0.62, y=0.55), [zone()],
    )

    assert decision.event_type == "ZONE_ENTRY"
    assert decision.severity == "HIGH"
    assert decision.metadata["zone_id"] == "demo-restricted"
    assert decision.metadata["severity_factors"]["boundary_crossing"] is True


@pytest.mark.asyncio
async def test_person_outside_the_one_camera_zone_is_not_an_intrusion():
    decision = await LocalSecurityEngine().evaluate_with_zones(
        context("outside", x=0.05, y=0.1), [zone()],
    )

    assert decision.event_type == "DETECTION"
    assert decision.severity == "INFO"


@pytest.mark.asyncio
async def test_third_separate_entry_in_window_is_classified_as_repeated_approach():
    engine = LocalSecurityEngine()
    decisions = []
    for index, second in enumerate((0, 30, 59), start=1):
        decisions.append(await engine.evaluate_with_zones(
            context(f"approach-{index}", x=0.62, y=0.55, second=second), [zone()],
        ))

    assert decisions[-1].event_type == "REPEATED_APPROACH"
    assert decisions[-1].severity == "MEDIUM"
    assert decisions[-1].metadata["repeated_approaches"] == 3


def test_confidence_alone_cannot_create_a_medium_or_urgent_severity():
    severity, _score = SeverityResolver.classify_perimeter(
        sensitivity=1, confidence=1.0, boundary_crossing=False,
        loitering_seconds=0, after_hours=False, people_in_zone=1,
        high_security=False,
    )

    assert severity.value == "LOW"


def test_after_hours_high_security_entry_escalates_to_critical():
    severity, _score = SeverityResolver.classify_perimeter(
        sensitivity=4, confidence=0.65, boundary_crossing=True,
        loitering_seconds=0, after_hours=True, people_in_zone=1,
        high_security=True,
    )

    assert severity.value == "CRITICAL"
