# SecurePulse final security audit

**Assessment date:** 2026-11-30  
**Scope:** static review of current source/configuration, test evidence available locally, and npm advisory audit. This is not a penetration test or complete source-history secret scan.

## Findings by priority

### P0 — Critical

No P0 issue was confirmed in this review. The missing backend, PostgreSQL, and physical acceptance evidence prevents treating this as proof of safety.

### P1 — High

- **Release verification gap:** backend authentication/authorization, dispatch races, SOS transactions, migration compatibility, and the complete supervisor lifecycle could not be executed because Python 3.12 and the backend test environment are missing. Do not deploy for emergency operation until those tests pass.
- **Physical and provider acceptance gap:** push delivery, alarm behavior, background tracking, evidence capture, and end-user response flow were not validated on devices or a real staging provider.

These are release blockers and verification gaps; they are not reproduced application vulnerabilities.

### P2 — Medium

- **Mobile dependency advisories:** after fixing the high reporter findings, npm reported 22 moderate reporter dependency advisories (20 production tree) and 3 moderate Marshal advisories. The available Expo remediation would downgrade the apps from SDK 58 to SDK 52; that broad incompatible change was not applied. Review compatible upstream releases as a separately tested dependency update.
- **SOS aggregation:** velocity signals are process-local. They preserve valid emergency reporting, but do not provide fleet-wide rate aggregation across multiple backend processes. Use shared gateway telemetry without suppressing legitimate new incidents.
- **Credential-bearing query strings:** the general event WebSocket still accepts an `access_token` query fallback, and short-lived evidence grants are returned in `?grant=` URLs. The in-repository dashboard stream uses its authenticated cookie path and no in-repository client was found using the WebSocket query fallback, but reverse-proxy/access logs may retain query strings. Redact query values in access logs and plan a compatibility-aware deprecation of query-token auth. Evidence grants are short lived and bound to the caller, evidence and property, but log redaction still matters.
- **Dashboard lint warnings:** six Fast Refresh export warnings and two hook warnings remain; they do not fail the build.
- **Infrastructure resilience:** live MQTT reconnect/ACL behavior, Frigate/camera health, stream behavior, and recovery were not exercised against deployed services.

### P3 — Low

- Root `README.md` describes migrations through `0027` while the current local chain continues through `0029`.

## Controls observed

- MQTT configuration sets `allow_anonymous false`. The Frigate principal can publish under `frigate/#` and read only its configured set topics; the backend principal can read the event/availability/system topics and has no write ACL.
- Authentication, property membership, role and assignment ownership checks appear across the existing API. Prior integration audit documents account/property-scoped access, active membership checks, signed evidence grants, validation and audit events.
- SOS creation uses idempotency, a partial active-SOS uniqueness constraint, and a velocity audit signal which does not reject a valid report. Invalid physical-button credentials have a separate short-window limiter.
- Dispatch uses source locks, active-assignment guards, unique constraints, bounded selection and durable outbox records. Transaction/race behavior was not validated on PostgreSQL in this run.
- Push remains explicitly disabled by default; enabling a provider requires environment configuration. No provider call or real emergency notification was made.
- A limited repository scan found no matches for common AWS access key, private-key, GitHub token, or long Expo-token patterns. It does not scan Git history, all credential formats, ignored files, or external secret stores.

## Dependency audit and changes

Reporter initially had three high-severity npm advisories. The direct `query-string` dependency had no source/test imports and was removed with its vulnerable `decode-uri-component` dependency. The Axios transitive `follow-redirects` package was updated to `1.16.3` in the lockfile, within the existing semver range. The current npm audit result has no high or critical advisories. No Expo SDK major upgrade was applied.

Current npm advisory counts:

| App | All dependencies | Production dependencies | High / critical |
|---|---:|---:|---:|
| Reporter | 22 moderate | 20 moderate | 0 / 0 |
| Marshal | 3 moderate | 3 moderate | 0 / 0 |
| Dashboard | 0 reported at install | — | 0 / 0 |

Counts are registry results at audit time and may change. Moderate advisories remain open for compatible SDK-specific review.

## Coverage limits

No dynamic security scan, penetration test, full dependency provenance review, formal privacy review, Git-history secret scan, PostgreSQL concurrency test, provider receipt acceptance, or device test was performed. The project is **not security-approved for production emergency use** until P1 evidence gaps are closed.
