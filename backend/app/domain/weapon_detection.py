"""Conservative classifier for weapon labels emitted by a configured Frigate model."""

from app.domain.security import SecurityDecision


def classify_weapon_label(
    label: str,
    confidence: float,
    *,
    enabled: bool,
    labels: tuple[str, ...],
    minimum_confidence: float,
) -> SecurityDecision | None:
    """Create a review-required decision only for an enabled, allowlisted label.

    This does not detect weapons in pixels. It trusts the configured Frigate
    detector's label and confidence, so detector/model validation is a separate
    acceptance requirement.
    """
    normalized_label = label.strip().casefold()
    allowed = {item.strip().casefold() for item in labels if item.strip()}
    if not enabled or normalized_label not in allowed or confidence < minimum_confidence:
        return None
    return SecurityDecision(
        event_type="WEAPON_DETECTED",
        score=round(confidence * 100),
        severity="HIGH",
        reason="Configured detector reported a potential weapon; operator review is required.",
        metadata={
            "weapon_label": normalized_label,
            "model_confidence": confidence,
            "requires_human_review": True,
        },
    )
