"""Follow Frigate's best frame for an anonymous native object track.

This is a media reference, not a face identity or a frozen incident-time image.
Frigate owns frame selection and replaces the image behind the event URL.
"""
import re


RECORDING_SNAPSHOT_SEGMENT = "/recording-snapshot/"
FRIGATE_IDENTIFIER = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,254}")


def valid_frame_time(value):
    return type(value) in (int, float) and 0 < value < 253402300799


def recording_snapshot_reference(source_id, frame_time):
    if FRIGATE_IDENTIFIER.fullmatch(source_id or "") and valid_frame_time(frame_time):
        return f"frigate://events/{source_id}{RECORDING_SNAPSHOT_SEGMENT}{frame_time:.6f}"
    return None


def recording_snapshot_time(reference, source_id):
    prefix = f"frigate://events/{source_id}{RECORDING_SNAPSHOT_SEGMENT}"
    if FRIGATE_IDENTIFIER.fullmatch(source_id or "") and reference.startswith(prefix):
        timestamp = reference[len(prefix):]
        if re.fullmatch(r"[0-9]{1,12}\.[0-9]{6}", timestamp) and valid_frame_time(float(timestamp)):
            return timestamp
    return None


def snapshot_selection(value):
    if not isinstance(value, dict):
        return None
    if not valid_frame_time(value.get("frame_time")):
        return None
    result = {"frame_time": value["frame_time"]}
    for key, maximum in (("score", 1), ("area", 2**53)):
        number = value.get(key)
        if type(number) in (float, int) and 0 <= number <= maximum:
            result[key] = number
    box = value.get("box")
    if (isinstance(box, (list, tuple)) and len(box) == 4
            and all(type(n) in (int, float) and 0 <= n <= 2**53 for n in box)
            and box[2] > box[0] and box[3] > box[1]):
        result["box"] = list(box)
    return result


def refresh_snapshot(evidence, detection, event):
    """Same row across revisions/restarts; ignore stale best-frame metadata."""
    previous = evidence.evidence_metadata or {}
    candidate = snapshot_selection(detection.metadata.get("snapshot"))
    selected = snapshot_selection(previous.get("snapshot"))
    metadata = {**previous, "source_event_id": detection.source_event_id,
                "selection_policy": "frigate_best_frame_per_track",
                "severity": event.severity}
    if candidate and (not selected or candidate["frame_time"] > selected["frame_time"]):
        metadata["snapshot"] = candidate
        # Snapshot box belongs to the chosen image, not the current live frame.
        metadata["bounding_box"] = candidate.get("box")
        metadata["face_visible"] = None
    if metadata != previous:
        evidence.evidence_metadata = metadata
