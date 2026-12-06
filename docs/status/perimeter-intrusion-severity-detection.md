# Perimeter intrusion and severity detection

**Demo scope:** one configured camera attached to one SecurePulse property.
The policy is camera-scoped, but demo setup and acceptance require only that
single camera. Multi-camera behavior is not part of this demo's acceptance.

## Architecture

The feature extends the existing pipeline:

`one RTSP camera -> Frigate person tracks -> authenticated MQTT inbox -> event processor -> local security rules -> existing SecurityEvent/Alert/outbox -> operator dashboard and existing marshal assignment flow`

It does not start a second detector or store person identity. Frigate's track ID
is used only as an anonymous event-lifecycle key. Event receipt uniqueness and
the existing incident key keep updates for one Frigate track from creating a
new incident on every frame.

For the demo, set `USE_LOCAL_SECURITY_ENGINE=true`. The event processor loads
the active perimeter polygons for the event's camera from PostgreSQL and passes
them only to the in-process security engine. The HTTP security-engine contract is
unchanged. Configure the schema with the reviewed Alembic migration
`0032_perimeter_zone_policy`; this change does not apply migrations.
Automatic first-eligible-marshal offers for HIGH/CRITICAL perimeter incidents
are opt-in with `AUTO_DISPATCH_PERIMETER_INCIDENTS=true` (default: false).

## Camera and zone configuration

1. Register the single demo RTSP camera under the demo property and confirm its
   Frigate camera name matches the configured Frigate camera.
2. Open the dashboard's **Perimeter policy** view while that camera is selected.
3. Save one or more polygon zones as JSON. Polygon coordinates are normalized
   to `[0, 1]` relative to the camera frame; `(0, 0)` is the upper-left.
4. Tune `sensitivity` from 1 to 5, `minimum_confidence`, `minimum_dwell_seconds`,
   and optional `restricted_hours` with the `Asia/Kolkata` timezone.

The dashboard editor starts with an example polygon. Replace its points with the
actual protected area visible in the demo camera. Zone writes are restricted to
the authenticated property owner/dispatcher, checked against the camera's
property, and recorded in the audit log. Reporters cannot configure policies.

The same API is available at `GET/PUT
/api/v1/dashboard/properties/{property_id}/cameras/{camera_id}/perimeter-zones`.
The camera-scoped bearer API is `GET/PUT
/api/v1/cameras/{camera_id}/perimeter-zones`.

## Detection behavior

- A person track must include valid confidence, frame geometry, and a bounding
  box. The person's bottom-center point is used for polygon membership.
- A person outside all active restricted zones remains informational; person
  presence alone does not create an intrusion incident.
- Entering a configured polygon creates one zone-entry decision after the
  configured minimum confidence and dwell threshold. Restricted hours can limit
  when a zone is treated as restricted.
- Loitering uses the existing 15-second rule. Repeated Frigate updates for the
  same track are deduplicated by the existing event receipt and incident key.
- Multiple active tracks on the one camera are counted only when their
  bottom-center points are inside the same zone. No cross-camera correlation or
  identity matching is performed.
- Three or more distinct restricted-zone entries into the same zone within the
  configured per-zone window (default ten minutes) are classified as
  `REPEATED_APPROACH`; the threshold and window are configurable per zone.
  Confidence, sensitivity, occupancy, schedule, and high-security policy also
  affect final severity. This counter is process-local and resets on backend
  restart.
- Vehicle recognition, weapons, tailgating, object removal, tamper detection,
  sensor fusion, and camera tripwire authoring are outside this one-camera demo
  implementation.

## Severity policy

Severity is calculated centrally from multiple policy/activity factors;
confidence alone is capped at ten points and cannot produce a medium-or-higher
incident.

| Factor | Score contribution |
|---|---:|
| Zone sensitivity 1-5 | 8 points per level |
| Detection confidence | 0-10 |
| Restricted-zone entry or configured line crossing | 35 |
| Loitering | 10 points; 20 at 15 seconds or more |
| During a configured restricted-hours window | 15 |
| Additional people inside the same zone | 6 each, up to 18 |
| At least three entries in the repeated-approach window | 22 |
| High-security zone | 10 |

Scores below 30 are LOW, 30-54 MEDIUM, 55-79 HIGH, and 80 or above CRITICAL
when at least one additional risk factor (after-hours, multiple people, or
high-security designation) applies. Every result stores its factor breakdown,
policy version, zone, confidence, and score with the existing security event.

## Dashboard, dispatch, and lifecycle

The dashboard policy editor configures this camera. Existing incident and alert
views display the camera/property, severity, detection time, zone, evidence and
incident status. With automatic dispatch enabled, the existing dispatcher
selects one eligible marshal using the normal property membership, duty,
availability, capacity, and ranking rules. If disabled, an authorized operator
can dispatch from the dashboard. Assignment offers notify only the selected
marshal through the existing opt-in provider. This demo does not silently
auto-resolve an event when camera activity ends and does not automatically
contact public emergency services.

The Marshal app continues to show assigned offers and active response details,
including the incident severity/evidence allowed by existing authorization. A
marshal is notified through the existing assignment flow once an operator
creates an offer. It does not broadcast perimeter alerts to every marshal.

Evidence continues to reference Frigate snapshot/clip objects and is delivered
through existing property and assignment authorization. No video copies are
created for this feature.

## Tests and current verification boundary

Automated coverage is added for: a person inside the one camera's restricted
zone, a person outside it, confidence-only LOW classification, and a combined
after-hours/high-security CRITICAL classification. Existing backend event,
deduplication, dashboard, and marshal tests cover the shared lifecycle paths.

The PRD brief requests broader simulation cases (vehicle, repeated approaches,
MQTT reconnect/failure, provider failure, and live dashboard/mobile acceptance).
Those cases are not evidence for this one-camera demo unless explicitly added and
run. No physical camera, live MQTT broker, real provider, or production
system is exercised by this implementation session. Migration behavior is verified
against a disposable PostgreSQL 16 database during integration.

### Integration with main, 6 December 2026

The feature branch is integrated with the restored marshal onboarding/navigation
and the mobile SDK/Compose fixes on main. The integration corrects the API's
dependency imports and the local engine's classmethod/frame-dimension handling.
External security-engine contracts and existing camera policies retain their
previous evaluation path when no persisted perimeter policies are configured.

Perimeter evaluation respects restricted hours and camera-specific confidence
thresholds. People counted elsewhere in the frame do not create a perimeter
incident. Automatic dispatch remains disabled by default, is exposed through the
Compose environment, and only offers HIGH/CRITICAL events when explicitly enabled.

Full policy replacement locks the camera row on PostgreSQL, preserves unrelated
zone types, and reports conflicting IDs without deleting data. The editor loads
the actual saved policy, requires explicit selection of an example polygon,
blocks saves after load failures, and provides a camera selector.

Added acceptance coverage includes cookie/bearer authorization, tenant isolation,
invalid polygon rejection, real ingestion using persisted zones, idempotent urgent
dispatch, concurrent PostgreSQL replacements, and migration upgrade/downgrade
preservation of existing zones. Browser checks cover save/reload/clear,
property switching, load failures, retry, and invalid JSON.

## One-camera demo runbook

- Provision a single property and one Frigate-connected RTSP camera.
- Apply migration `0032_perimeter_zone_policy` only to the intended demo/test DB.
- Enable the local security engine and confirm the MQTT inbox/Frigate listener is
  healthy.
- Enable `AUTO_DISPATCH_PERIMETER_INCIDENTS=true` only for a supervised staging
  demo with test marshal accounts. Keep real notification providers disabled or
  use the recording fake.
- Add an active polygon around the protected entrance/area using the live camera
  frame as reference.
- Use staged, consented walk-throughs. Confirm outside-zone person tracks remain
  informational and inside-zone tracks create a single classified incident.
- Have an authorized operator review/acknowledge and create a test marshal offer.
  Verify only the assigned eligible test marshal receives it.
- Keep real external providers disabled; use fake/test delivery only.
