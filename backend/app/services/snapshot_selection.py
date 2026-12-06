"""Follow Frigate's best frame for an anonymous native object track.

This is a media reference, not a face identity or a frozen incident-time image.
Frigate owns frame selection and replaces the image behind the event URL.
"""
import math


def snapshot_selection(value):
    if not isinstance(value, dict):
        return None
    result = {}
    for key in ("frame_time", "score", "area"):
        number = value.get(key)
        if (isinstance(number, (int, float)) and not isinstance(number, bool)
                and math.isfinite(number) and number >= 0
                and (key != "score" or number <= 1)):
            result[key] = number
    box = value.get("box")
    if (isinstance(box, (list, tuple)) and len(box) == 4
            and all(isinstance(n, (int, float)) and not isinstance(n, bool)
                    and math.isfinite(n) and n >= 0 for n in box)
            and box[2] > box[0] and box[3] > box[1]):
        result["box"] = list(box)
    return result if "frame_time" in result else None


def refresh_snapshot(evidence, detection, event):
    """Same row across revisions/restarts; ignore stale best-frame metadata."""
    previous = evidence.evidence_metadata or {}
    candidate = snapshot_selection(detection.metadata.get("snapshot"))
    selected = previous.get("snapshot", {})
    metadata = {**previous, "source_event_id": detection.source_event_id,
                "selection_policy": "frigate_best_frame_per_track",
                "severity": event.severity}
    if candidate and candidate["frame_time"] > selected.get("frame_time", -1):
        metadata["snapshot"] = candidate
        # Snapshot box belongs to the chosen image, not the current live frame.
        metadata["bounding_box"] = candidate.get("box")
    if metadata != previous:
        evidence.evidence_metadata = metadata
