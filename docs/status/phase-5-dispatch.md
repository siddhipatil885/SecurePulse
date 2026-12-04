# Phase 5: Shared marshal fleet and dispatch

## Scope

Marshal profiles can serve incidents in any active property where they have an active `marshal` membership. Membership is the coverage boundary: there is no automatic radius-based or polygon territory enrollment. Capacity and open assignments are counted across all properties for the shared profile.

Property operators certify marshal capabilities through `PUT /api/v1/dispatch/marshals/{marshal_profile_id}/capabilities?property_id={id}`. Dispatch endpoints accept optional `required_capabilities`; the available-marshal query can filter on the same list. Required capabilities are stored on the assignment and rechecked when an offer is accepted. Dispatchers can certify uppercase alphanumeric labels (underscores allowed). Existing profiles receive no implicit certifications.

Automatic selection filters for active and approved profiles, active users, active marshal membership in the incident property, active property, fresh on-duty/available state, free capacity, and any required property-certified capabilities. It ranks remaining responders with a score based on estimated travel seconds, workload ratio, availability recency, and a penalty for missing or stale location. Travel seconds use recent device speed or a conservative fallback; when a destination is missing, selection uses workload and availability recency. Emergency SOS uses a smaller workload penalty than routine calls. Profile ID gives deterministic tie-breaking.

Offer creation locks the incident and responder rows and performs a global profile-capacity check. Existing unique active-assignment indexes, versioned acceptance, offer expiry, team/broadcast creation, reassignment and escalation remain in place. Marshal APIs now expose assignments from every property where the marshal has active membership. Assignment details still require active membership in that assignment's property. Precise location remains available only via property-authorized operator or assigned-marshal APIs.

## API additions/changes

- `GET /api/v1/dispatch/eligible-marshals` now uses shared property membership and accepts repeated `required_capabilities` query values. Its response includes property-certified capabilities.
- `PUT /api/v1/dispatch/marshals/{id}/capabilities?property_id={id}` replaces the certified capability set and writes an audit record.
- Offer, team, broadcast, and automatic dispatch requests accept `required_capabilities` (empty by default for compatibility).
- Assignment responses include `required_capabilities`; the operator assignment-history response includes team-member names/statuses.
- Marshal workspace assignment listing and detail use current property membership rather than the profile's original property only.

## Database

Migration `0028_shared_marshal_fleet` adds `marshal_property_capabilities` and an assignment `required_capabilities` JSON snapshot. It follows the local `0027_active_sos_uniqueness` migration. No migration was run as part of local implementation.

## Limitations

- Fleet coverage is explicitly granted per-property membership. Polygon/geospatial territory definitions and automatic neighbor-property enrollment are not implemented.
- Certified capabilities are property-specific labels, not a regulated credential verification system. Operators must verify certification before setting them.
- Reusable standing marshal teams are not modeled; team membership is represented by the existing per-incident team assignments.
- Dispatch ETA ranking uses location and speed estimates; it does not call the optional road-routing provider per candidate. Assignment tracking can still use the existing route-aware ETA view.
- Dashboard UI shows available responders, certified capabilities, assignment/team history, current dispatch state and authorized live position on incident details. Capability certification is exposed by API but does not yet have a dedicated dashboard editor.
- Backend tests could not be run in this environment because `backend/.venv` and installed SQLAlchemy/pytest dependencies are absent. The added shared-fleet regression test therefore remains unexecuted here.
