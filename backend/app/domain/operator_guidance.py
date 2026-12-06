"""Shared operator priority and first-response guidance for incidents."""

from dataclasses import dataclass


@dataclass(frozen=True)
class OperatorGuidance:
    priority: str
    recommended_action: str


_GUIDANCE = {
    "CRITICAL": OperatorGuidance(
        "IMMEDIATE",
        "Review now, confirm dispatch, and notify the on-duty supervisor.",
    ),
    "HIGH": OperatorGuidance(
        "URGENT",
        "Review evidence promptly; dispatch a responder when the event is credible.",
    ),
    "MEDIUM": OperatorGuidance(
        "PROMPT REVIEW",
        "Review the event and evidence; acknowledge or escalate if activity is confirmed.",
    ),
    "LOW": OperatorGuidance(
        "ROUTINE",
        "Check the camera context and monitor before dispatching a responder.",
    ),
    "INFO": OperatorGuidance(
        "INFORMATIONAL",
        "No immediate response is recommended; review if other evidence corroborates it.",
    ),
}

_UNRATED = OperatorGuidance(
    "UNRATED",
    "Review the event details and assign a severity before choosing a response.",
)


def operator_guidance(severity: str | None) -> OperatorGuidance:
    """Return a stable priority/action pair for dashboard and alert payloads."""
    return _GUIDANCE.get((severity or "").upper(), _UNRATED)
