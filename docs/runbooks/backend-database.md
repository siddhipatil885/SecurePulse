# Backend and PostgreSQL Operations Runbook

## Nonproduction-first rule

Never run a migration, restore, destructive SQL, or seed operation against a
Neon target until its project, branch, database, and owner have been confirmed.
Use a disposable Neon branch or a dedicated local PostgreSQL database for the
first upgrade and restore rehearsal. Do not print `DATABASE_URL` or commit it.

## Local verification

For real database acceptance checks against a configured development target:

```powershell
cd backend
$env:RUN_POSTGRES_TESTS='1'
.\.venv\Scripts\python.exe -m pytest -q
```

The suite creates and migrates a unique `securepulse_test_<uuid>` schema. Its
search path excludes public; cleanup drops only that generated schema. A hard
process kill may leave the schema behind: inspect ownership and the exact name
before removing it. Ordinary runs without this flag explicitly skip database
acceptance tests. CI runs them against an ephemeral PostgreSQL 16 service.

Migration 0007 was corrected to accept both fresh 0001 objects and legacy Neon
objects. Already-upgraded databases do not rerun it. Prefer forward repair over
downgrades on shared targets. Migration 0007 explicitly refuses downgrade because
it cannot reconstruct the original legacy schema without risking evidence loss.
The reversal test exercises 0008 and 0009 only in isolated test data.
Migration 0009 aligns the event-to-camera foreign key with the model's cascade
behavior. It is prepared for review; it has not been applied to public Neon tables.

When running `python -m scripts.smoke_api` with authentication enabled, supply a
read-scoped bearer token through `SMOKE_API_TOKEN`. The script fails clearly if
the token is missing and never prints it. Do not disable production auth for a
smoke test.

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
pytest -p no:cacheprovider -q
alembic heads
alembic history
```

Generate PostgreSQL migration SQL without connecting to a database:

```powershell
$env:DATABASE_URL='postgresql://offline:offline@localhost/securepulse_offline'
alembic upgrade head --sql
```

Run the non-destructive recovery rehearsal against the configured development
database. It creates dedicated test rows, captures them as a logical backup,
deletes and restores them, verifies ownership and content, and rolls back the
entire transaction:

```powershell
python -m scripts.smoke_backup_restore
```

The 2026-10-20 Neon rehearsal completed in 4.08 seconds with no residual rows.
This verifies application-level logical recovery; it does not replace a full
physical backup or disposable Neon branch restore before production.

## Approved development database procedure

After a team member identifies the safe target:

1. Confirm it is not the production branch/database.
2. Record the current application commit and `alembic current` output.
3. Create or verify a recoverable database branch/backup.
4. Run `alembic upgrade head` once against the disposable target.
5. Run the backend tests and smoke-test health, camera, incident, history, and
   evidence endpoints.
6. Check that legacy rows belong to `legacy-unassigned`; do not silently assign
   them to a real property.
7. Exercise an upgrade failure on another disposable target and verify that
   PostgreSQL transactional DDL leaves no partial migration.
8. Rehearse restore/branch reset using test data and record elapsed time.

## Failure behavior

- Database connection failure makes `/health/ready` return HTTP 503.
- Ingestion transaction failures roll back receipt, incident, history,
  evidence, alert, and outbox changes together.
- Realtime publishing occurs after commit; clients must refetch persisted state
  following a disconnect.
- A notification failure never deletes or rolls back the incident.

## Retention decisions

Retention durations are product/privacy decisions and are intentionally not
invented here. Approve and document separate periods for:

- raw snapshots and clips;
- source-event receipts and raw payload fields;
- incidents and immutable status/audit history;
- assignments and marshal availability/location;
- notification payloads and delivery attempts.

Until approved, do not add automatic deletion jobs. Store media references in
PostgreSQL, never video or image binaries.

## Production-change gate

Set `EVIDENCE_ROOT` to a dedicated archive directory and supply `JWT_SECRET`
before enabling file playback. Grant URLs contain a short-lived credential;
configure reverse proxies to omit query strings from access logs. Application
logs redact JWTs and database/RTSP URLs. Protect the archive from untrusted local
writers, and do not place configuration files or unrelated files in it.

A production migration requires peer review of the migration chain, a tested
backup/restore path, an approved maintenance/rollback plan, and confirmation
that all applications using the database understand mandatory `property_id`
fields. This repository does not automatically migrate Neon at startup.

### Static review notes for the current source chain

The checked-in migrations now include multiple branches that converge at
`0030_merge_response_heads`. After `0023_marshal_field_tools`, the source has
parallel `0024_camera_onboarding` and `0024_closure_reports` revisions; the SOS
and MQTT work also has parallel descendants. The merge migration joins
`0024_closure_reports`, `0027_mqtt_inbox_processing_lease`, and
`0029_preferred_language`. Numeric filename prefixes are therefore not unique;
use Alembic revision IDs and `alembic heads` to determine the graph. This is a
source inspection, not a database rehearsal. The rehearsal below predates these
migrations and only covered through `0023_marshal_field_tools`.

- `0005_tenancy_operations` creates `legacy-unassigned` and backfills existing
  cameras and events to it before adding non-null property ownership. Compare
  resulting row counts and ownership with the approved tenant mapping; do not
  silently treat this bucket as a real property.
- `0007_align_legacy` performs data cleanup, changes several column types,
  converts event metadata to JSONB, and is deliberately irreversible. Check
  legacy metadata values for valid JSON and compare pre/post counts and sample
  values on a disposable copy. A backup restore or forward repair is the
  rollback plan.
- `0020_marshal_onboarding` marks every existing marshal unavailable/off-duty
  and requires onboarding review. Confirm this is the intended operational
  cutover before applying it.
- `0019_broadcast_offers`, `0021_dispatch_teams`, and `0023_marshal_field_tools`
  rebuild partial unique assignment indexes as offer/team statuses change.
  Inspect active assignments for duplicates under each target predicate,
  including duplicate pending offers per marshal, before rebuilding the
  indexes. These index operations are not concurrent builds and may block
  assignment writes while they run.
- `0022_marshal_location_history` adds incident-scoped GPS history. The API and
  worker apply a 24-hour retention window, but confirm that duration against the
  approved privacy policy before production use.
- `0023_marshal_field_tools` creates assignment evidence and chat tables. Its
  downgrade intentionally raises `NotImplementedError` to avoid discarding
  response evidence/chat; plan forward repair or tested restore, not downgrade,
  as rollback.
- `0024_camera_onboarding` adds nullable camera connection and encrypted
  credential fields. Review existing camera records and verify the configured
  credential-encryption key and backup procedure before onboarding cameras.
- `0024_closure_reports` adds incident closure snapshots. Its downgrade raises
  `NotImplementedError`; preserve report data with forward repair or a tested
  restore rather than downgrading.
- `0025_sos` adds nullable property coordinates and panic-button records. Confirm
  coordinates and panic-button ownership are reviewed before enabling physical
  panic-button workflows.
- `0026_mqtt_event_inbox` and `0027_mqtt_inbox_processing_lease` add durable
  MQTT event intake and worker-recovery state. Verify duplicate handling,
  retention, and retry behavior in a disposable database before enabling the
  MQTT worker against production data.
- `0030_merge_response_heads` joins the closure-report, MQTT, and response
  migration branches without applying schema operations of its own. Confirm all
  parent revisions are present before upgrading a database with a branched
  migration history.

These observations do not establish runtime compatibility with the existing
host database. Production approval still requires generated SQL, duplicate-data
preflight, a disposable-copy migration rehearsal, and a verified backup restore.

### Local rehearsal evidence — 2026-11-29

On a temporary PostgreSQL 16.16 cluster and a temporary Python 3.12 environment,
Alembic generated PostgreSQL SQL for all 23 revisions then present (744 lines)
and upgraded a fresh scratch database through `0023_marshal_field_tools`. The
SQL artifact is at `/private/tmp/securepulse-upgrade-head.sql` on the review
machine; it contains migration statements only and is not part of the
repository.

The PostgreSQL acceptance files passed **12 tests**, including the populated
forward/reverse migration case and dispatch concurrency cases. The repository's
rollback-only logical backup/restore smoke script passed. A custom-format
`pg_dump` was also restored into a second scratch database; both databases
reported revision `0023_marshal_field_tools`, 2 seeded cameras, 1 property and
29 public tables. Temporary test schemas were dropped by their fixtures.

This rehearsal started from a fresh database. It does not test the production
database's current revision, legacy data distribution, production row counts,
or the actual backup service. Before production, repeat the upgrade on a
disposable restore/copy of the target database, inspect ownership and duplicate
assignment preflight results, and verify a restore through the production backup
mechanism. The temporary cluster and dependency environment are not a substitute
for those checks.
