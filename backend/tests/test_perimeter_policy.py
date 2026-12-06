from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.domain.security import SecurityContext
from app.integrations.local_security_engine import LocalSecurityEngine
from app.security.severity.resolver import SeverityResolver
from app.security.config import SecurityConfig
from app.security.engine import SecurityEngine
from app.security.models import Point, Zone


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


@pytest.mark.asyncio
async def test_camera_wide_people_outside_the_perimeter_do_not_create_an_incident():
    observation = context('outside', x=0.05, y=0.1).model_copy(update={'active_person_count': 4})
    decision = await LocalSecurityEngine().evaluate_with_zones(observation, [zone()])
    assert decision.event_type == 'DETECTION'


@pytest.mark.asyncio
async def test_loitering_outside_restricted_hours_is_informational():
    policy = zone()
    policy.policy['restricted_hours'] = [{'weekdays': list(range(7)), 'start': '20:00', 'end': '06:00'}]
    engine = LocalSecurityEngine()
    for second in (0, 30):
        decision = await engine.evaluate_with_zones(context('visitor', x=0.62, y=0.55, second=second), [policy])
        assert decision.event_type == 'DETECTION'


@pytest.mark.asyncio
async def test_missing_dimensions_cannot_trigger_an_unverified_perimeter_incident():
    observation = context('unknown', x=0.62, y=0.55).model_copy(update={'frame_width': None, 'frame_height': None, 'active_person_count': 4})
    decision = await LocalSecurityEngine().evaluate_with_zones(observation, [zone()])
    assert decision.event_type == 'DETECTION'


@pytest.mark.asyncio
async def test_cameras_without_persisted_policies_keep_existing_configured_rules():
    legacy_zone = Zone(id='legacy', name='Legacy zone', camera_id='1',
        polygon=[Point(x=x, y=y) for x, y in [(500, 200), (900, 200), (900, 475), (500, 475)]])
    engine = LocalSecurityEngine(SecurityEngine(SecurityConfig(zones=[legacy_zone])))
    decision = await engine.evaluate_with_zones(context('legacy-track', x=0.62, y=0.55), [])
    assert decision.event_type == 'ZONE_ENTRY'
    assert decision.metadata['zone_id'] == 'legacy'


@pytest.mark.asyncio
async def test_legacy_camera_confidence_threshold_is_not_lowered_by_default_zone_values():
    legacy_zone = Zone(id='legacy', name='Legacy zone', camera_id='1',
        polygon=[Point(x=x, y=y) for x, y in [(500, 200), (900, 200), (900, 475), (500, 475)]])
    engine = LocalSecurityEngine(SecurityEngine(SecurityConfig(confidence_threshold=0.9, zones=[legacy_zone])))
    decision = await engine.evaluate_with_zones(context('legacy-low-confidence', x=0.62, y=0.55, confidence=0.8), [])
    assert decision.event_type == 'DETECTION'


@pytest.mark.asyncio
async def test_lower_perimeter_threshold_does_not_lower_camera_wide_rule_thresholds():
    policy = zone()
    policy.policy['minimum_confidence'] = 0.2
    engine = LocalSecurityEngine(SecurityEngine(SecurityConfig(confidence_threshold=0.8)))
    observation = context('outside', x=0.05, y=0.1, confidence=0.35).model_copy(update={'active_person_count': 4})
    assert (await engine.evaluate_with_zones(observation, [policy])).event_type == 'DETECTION'
    assert (await engine.evaluate_with_zones(context('inside', x=0.62, y=0.55, confidence=0.35), [policy])).event_type == 'ZONE_ENTRY'
