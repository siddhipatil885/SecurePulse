"""Conservative classifier for weapon labels emitted by a configured detector."""

from app.domain.security import SecurityDecision

WEAPON_EVENT_TYPES = frozenset({
    "WEAPON_DETECTED",
    "PISTOL_DETECTED",
    "KNIFE_DETECTED",
    "CORRELATED_SECURITY_INCIDENT",
})

_EVENT_TYPE_BY_LABEL = {
    "pistol": "PISTOL_DETECTED",
    "knife": "KNIFE_DETECTED",
}


def classify_weapon_label(
    label: str,
    confidence: float,
    *,
    enabled: bool,
    labels: tuple[str, ...],
    minimum_confidence: float,
    source_model: str = "frigate",
) -> SecurityDecision | None:
    """Create a review-required decision only for an enabled, allowlisted label.

    This does not detect weapons in pixels. It trusts the configured detector's
    label and confidence, so detector/model validation is a separate acceptance
    requirement.
    """
    normalized_label = label.strip().casefold()
    allowed = {item.strip().casefold() for item in labels if item.strip()}
    if not enabled or normalized_label not in allowed or confidence < minimum_confidence:
        return None
    event_type = _EVENT_TYPE_BY_LABEL.get(normalized_label, "WEAPON_DETECTED")
    return SecurityDecision(
        event_type=event_type,
        score=round(confidence * 100),
        severity="HIGH",
        reason=f"Configured {source_model} detector reported a potential {normalized_label}; operator review is required.",
        metadata={
            "weapon_label": normalized_label,
            "model_confidence": confidence,
            "source_model": source_model,
            "requires_human_review": True,
        },
    )
