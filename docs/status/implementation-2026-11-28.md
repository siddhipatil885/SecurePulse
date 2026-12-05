# Implementation review — 2026-11-28

> Historical pre-merge snapshot. Newer `main` work supersedes the token portal,
> direct-completion dispatch, provisioning commands and separate timeout worker
> described below. Use [the current merge report](merge-verification-2026-11-29.md)
> and [dispatch runbook](../runbooks/dispatch.md) for current behavior.

The October repository audit predates the current backend and mobile app. This
review inspected the executable implementation, preserved the existing local
Phase 3 changes and used the existing tests as its baseline. It does not claim
that every research/production roadmap item is complete.

## Completed in this review

- Operator dashboard bearer authentication, memory-only credentials, functional
  navigation, camera listing, authenticated WebRTC signaling and retry/cleanup.
- Paginated camera/severity event filtering, backend active-alert filtering,
  incident details, reasons, history, evidence and legal review commands.
  Alert counts are queried separately from recent events, so older active alerts
  remain visible. Dashboard lists show up to 100 cameras/100 recent events and
  100 alert previews; Events/Alerts offer full server pagination.
- Reconnecting authenticated WebSockets, REST reconciliation every 30 seconds,
  stale-track clearing, browser protocol-header authentication, and periodic
  token-expiration checks. This remains a single-process realtime publisher;
  REST reconciliation is not a durable event cursor/replay service.
- Event-specific snapshot/clip catalog and playback, including clips first
  reported on source end. Legacy latest-camera snapshot references resolve
  through their source event. Arbitrary camera images are not incident evidence.
- Explicit owner-confirmed dispatch, active membership checks, fresh availability,
  capacity limits, one active assignment, versioned/idempotent responder actions,
  timeline/audit records and transactional closure/cancellation.
- Timeout/rejection reassignment worker, exhaustion escalation outbox and a
  responsive marshal portal with assigned incident context and duty heartbeat.
- Optional webhook outbox worker with retries, provider deduplication keys,
  receipts, obsolete-offer cancellation and dead letters. No real provider called.
- Local token/provisioning commands, frontend CI, real browser smoke tests,
  PostgreSQL dispatch race tests, Frigate configuration/path/persistence fixes,
  and repaired dashboard dependency vulnerabilities (`npm audit`: zero).

## Verification

Final local results: backend **247 passed, 9 skipped**; dashboard **7 tests and
2 browser scenarios passed**, with clean lint and a successful production build;
reporter **26 tests passed** and TypeScript passed. The nine skipped tests need
PostgreSQL. The browser scenarios used intercepted API responses.

Commands are reproducible from their respective project directories:

```powershell
# backend
python -m pytest -q

# backend/dashboard
npm test
npm run lint
npm run build
npm run test:e2e

# mobile/reporter-app
npm run typecheck
npm test
```

The browser smoke suite uses an intercepted API to exercise operator sign-in,
incident review/dispatch and the responder lifecycle at desktop/phone widths.
It does not simulate a real detector or prove live WebRTC playback. Screenshots
are generated in ignored `backend/dashboard/test-results/` for visual checks.

Backend API tests exercise SQL persistence with isolated SQLite. The existing
and new PostgreSQL integration cases run only with `RUN_POSTGRES_TESTS=1` and
a disposable PostgreSQL instance; they create/drop randomly named test schemas.
They were skipped locally because PostgreSQL and Docker were unavailable.
The backend CI job supplies PostgreSQL and runs those cases.

## Work still requiring infrastructure or product scope

| Area | Outstanding work |
| --- | --- |
| Live integration | Start Docker/PostgreSQL, validate migrations/row-lock races, publish a real camera or labelled sample, verify MQTT → evidence → owner confirmation → response on the live stack. |
| Devices | Validate native reporter streaming/cleanup and remote ICE/network paths on real Android/iOS devices. |
| Notifications | Configure an actual routing provider and verify device receipt, background delivery, outages and recovery. Native push/SMS integrations and dead-letter redrive UI remain open. |
| Ingestion durability | Current MQTT subscriber still uses QoS 0 and process-scheduled work. Database receipts deduplicate committed events, but do not guarantee delivery through outages. Durable consumption, poison-message quarantine and restart/replay proof remain open. |
| Production deployment | Development Compose is not a production deployment: broker identity/TLS/ACLs, external secrets/TLS, image/dependency pinning/scanning, capacity testing and operational monitoring remain required. |
| Realtime scale | A shared durable stream/cursor is needed for multi-process fan-out and complete live replay. Current clients recover state through REST. |
| Governance | Approved retention/legal-hold/deletion automation, backup/restore objectives, access policy and privacy review require deployment decisions. |
| Product extensions | Zone/rule administration UI, native marshal push/navigation, cross-camera identity/GPU work and advanced AI are separate backlog items. |

For operating the implemented flow, see [the dispatch runbook](../runbooks/dispatch.md).
