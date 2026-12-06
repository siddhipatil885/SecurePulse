"""
Centralised severity resolver.

Keeps severity-string logic in a single place so that rules do not
scatter magic strings throughout the codebase.

Default mapping:
    PERSON_DETECTED  → INFO
    ZONE_ENTRY       → MEDIUM
    LOITERING        → HIGH
    MULTIPLE_PERSONS → MEDIUM

Overrides can be supplied via ``SecurityConfig.severity_map``.
"""

from __future__ import annotations

from app.security.models import EventType, Severity


# Default severity for each event type.
_DEFAULTS: dict[str, Severity] = {
    EventType.PERSON_DETECTED.value: Severity.INFO,
    EventType.ZONE_ENTRY.value: Severity.MEDIUM,
    EventType.LOITERING.value: Severity.HIGH,
    EventType.MULTIPLE_PERSONS.value: Severity.MEDIUM,
    EventType.REPEATED_APPROACH.value: Severity.MEDIUM,
}


class SeverityResolver:
    """Resolve the final severity for a given event type.

    Args:
        overrides: Optional ``{event_type_value: severity_value}`` dict
            to override the built-in defaults.
    """

    def __init__(self, overrides: dict[str, str] | None = None) -> None:
        self._map: dict[str, Severity] = dict(_DEFAULTS)
        self._overrides: dict[str, Severity] = {}
        if overrides:
            for event_type, severity_str in overrides.items():
                severity = Severity(severity_str)
                self._map[event_type] = severity
                self._overrides[event_type] = severity

    def get_severity(self, event_type: str | EventType,
                     fallback: Severity | None = None) -> Severity:
        """Return the severity for *event_type*.

        Falls back to ``Severity.INFO`` for unknown event types.
        """
        key = event_type.value if isinstance(event_type, EventType) else event_type
        return self._overrides.get(key, fallback or self._map.get(key, Severity.INFO))

    @staticmethod
    def classify_perimeter(*, sensitivity: int, confidence: float,
                           boundary_crossing: bool, loitering_seconds: float,
                           after_hours: bool, people_in_zone: int,
                           high_security: bool, repeated_approaches: int = 0) -> tuple[Severity, int]:
        """Score a perimeter event using independent policy and activity facts.

        Confidence contributes at most ten points and cannot create a
        medium-or-higher incident by itself.
        """
        score = max(1, min(5, sensitivity)) * 8
        score += round(max(0.0, min(1.0, confidence)) * 10)
        score += 35 if boundary_crossing else 0
        score += 20 if loitering_seconds >= 15 else (10 if loitering_seconds > 0 else 0)
        score += 15 if after_hours else 0
        score += min(max(0, people_in_zone - 1), 3) * 6
        score += 22 if repeated_approaches >= 3 else 0
        score += 10 if high_security else 0
        if score >= 80 and (after_hours or people_in_zone >= 2 or high_security):
            return Severity.CRITICAL, min(100, score)
        if score >= 55:
            return Severity.HIGH, min(100, score)
        if score >= 30:
            return Severity.MEDIUM, min(100, score)
        return Severity.LOW, min(100, score)
