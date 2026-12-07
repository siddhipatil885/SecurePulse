from types import SimpleNamespace

import pytest

from app.integrations.frigate import FrigateEventParser
from app.services.event_processor import EventProcessor


@pytest.mark.asyncio
async def test_weapon_labeled_frigate_event_becomes_review_required_decision():
    event = FrigateEventParser().parse({
        "type": "new",
        "after": {
            "id": "synthetic-weapon-1",
            "camera": "test_camera",
            "label": "Firearm",
            "top_score": 0.91,
            "start_time": 1_700_000_000.0,
            "end_time": None,
            "box": [10, 10, 80, 100],
        },
    })
    processor = EventProcessor(
        session=None,
        camera_repository=None,
        event_repository=None,
        weapon_detection_enabled=True,
        weapon_detection_labels=("firearm",),
        weapon_detection_min_confidence=0.8,
    )

    decision = await processor._get_security_decision(event, SimpleNamespace(id=1), None)

    assert decision is not None
    assert decision.event_type == "WEAPON_DETECTED"
    assert decision.severity == "HIGH"
    assert decision.metadata["weapon_label"] == "firearm"
    assert decision.metadata["requires_human_review"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "confidence", "enabled", "labels", "minimum", "expected"),
    [
        ("gun", 0.95, False, ("gun",), 0.8, None),
        ("gun", 0.79, True, ("gun",), 0.8, None),
        ("knife", 0.99, True, ("firearm",), 0.8, None),
        ("gun_like", 0.99, True, ("gun",), 0.8, None),
        ("Gun", 0.8, True, ("gun",), 0.8, "WEAPON_DETECTED"),
    ],
)
async def test_weapon_detection_is_opt_in_exact_label_and_confidence_gated(
    label, confidence, enabled, labels, minimum, expected
):
    processor = EventProcessor(
        session=None,
        camera_repository=None,
        event_repository=None,
        weapon_detection_enabled=enabled,
        weapon_detection_labels=labels,
        weapon_detection_min_confidence=minimum,
    )
    event = SimpleNamespace(object_type=label, confidence=confidence)

    decision = await processor._get_security_decision(event, SimpleNamespace(id=1), None)

    assert (decision.event_type if decision else None) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["update", "end"])
async def test_update_crossing_threshold_creates_review_incident_without_external_engine(phase):
    from unittest.mock import AsyncMock
    from tests.test_event_processor import make_processor, make_detection
    from app.models.security_event import SecurityEvent
    from app.models.operations import NotificationOutbox, Assignment

    prior = SecurityEvent(id=10, camera_id=1, frigate_event_id="frigate-123",
                          event_type="DETECTION", object_type="firearm", confidence=0.6,
                          severity="INFO", status="UNCLASSIFIED", event_metadata={})
    publisher = AsyncMock()
    processor, session, _, repository = make_processor(existing=prior, publisher=publisher)
    processor.weapon_detection_enabled = True
    processor.weapon_detection_labels = ("firearm",)
    result = await processor.process(make_detection(
        object_type="firearm", confidence=0.95, metadata={"lifecycle": phase}))
    assert result.event.event_type == "WEAPON_DETECTED"
    assert result.event.severity == "HIGH"
    added = [call.args[0] for call in session.add.call_args_list]
    assert any(isinstance(item, NotificationOutbox) for item in added)
    assert not any(isinstance(item, Assignment) for item in added)
    repository.create.assert_called_once()
    publisher.publish.assert_awaited_once_with(result.event)


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled,confidence", [(True, 0.5), (True, 0.9), (False, 0.9)])
async def test_source_end_preserves_firearm_review_and_peak_confidence(enabled, confidence):
    from tests.test_event_processor import make_processor, make_detection
    from app.models.security_event import SecurityEvent

    incident = SecurityEvent(id=10, camera_id=1, property_id=1, frigate_event_id="frigate-123",
                             event_type="WEAPON_DETECTED", object_type="firearm", confidence=0.95,
                             severity="HIGH", status="OPEN", event_metadata={},
                             incident_key="frigate:frigate-123:type:WEAPON_DETECTED")
    processor, session, _, repository = make_processor(existing=incident)
    repository.get_by_incident_key.return_value = incident
    processor.weapon_detection_enabled = enabled
    processor.weapon_detection_labels = ("firearm",)
    result = await processor.process(make_detection(
        object_type="firearm", confidence=confidence, metadata={"lifecycle": "end"}))
    assert result.event.status == "OPEN"
    assert result.event.confidence == 0.95
    repository.create.assert_not_called()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_redelivered_firearm_receipt_does_not_publish_or_create_again():
    from unittest.mock import AsyncMock
    from tests.test_event_processor import make_processor, make_detection

    publisher = AsyncMock()
    processor, session, _, repository = make_processor(publisher=publisher)
    incident = SimpleNamespace(id=10, event_type="WEAPON_DETECTED")
    repository.get_receipt.return_value = SimpleNamespace(security_event=incident)
    processor.weapon_detection_enabled = True
    processor.weapon_detection_labels = ("firearm",)
    result = await processor.process(make_detection(object_type="firearm"))
    assert result.duplicate
    repository.create.assert_not_called()
    publisher.publish.assert_not_awaited()
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_person_still_uses_existing_security_engine_when_weapon_feature_enabled():
    from unittest.mock import AsyncMock
    from tests.test_event_processor import make_processor, make_detection
    from app.domain.security import SecurityDecision

    engine = AsyncMock()
    engine.evaluate.return_value = SecurityDecision(event_type="INTRUSION", score=90, severity="HIGH")
    processor, _, _, _ = make_processor(security_engine=engine)
    processor.weapon_detection_enabled = True
    processor.weapon_detection_labels = ("firearm",)
    result = await processor.process(make_detection(object_type="person"))
    assert result.event.event_type == "INTRUSION"
    engine.evaluate.assert_awaited_once()


def test_pistol_and_knife_labels_produce_distinct_event_types():
    from app.domain.weapon_detection import classify_weapon_label

    pistol = classify_weapon_label(
        "pistol", 0.87, enabled=True, labels=("pistol",), minimum_confidence=0.5, source_model="yolov7-pistol-knife-onnx"
    )
    assert pistol is not None
    assert pistol.event_type == "PISTOL_DETECTED"
    assert pistol.metadata["weapon_label"] == "pistol"
    assert pistol.metadata["source_model"] == "yolov7-pistol-knife-onnx"

    knife = classify_weapon_label("knife", 0.82, enabled=True, labels=("pistol", "knife"), minimum_confidence=0.5)
    assert knife is not None
    assert knife.event_type == "KNIFE_DETECTED"


def test_onnx_weapon_detector_reports_unavailable_without_fabricating():
    from app.integrations.weapon_detector import OnnxWeaponDetector

    res = OnnxWeaponDetector("/nonexistent/best.onnx").predict(b"not-an-image")
    assert res.available is False
    assert res.predictions == []
    assert res.reason is not None
