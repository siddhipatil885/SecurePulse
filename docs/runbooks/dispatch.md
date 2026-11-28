# Dispatch and notification operations

## Start the application

From `backend`, install `requirements-test.txt` into a virtual environment,
configure `.env` from `.env.example`, and run `alembic upgrade head`.
For authenticated owner review and response, set `AUTH_ENABLED=true` and a
random `JWT_SECRET` of at least 32 characters. Use TLS outside local development.

Start the API with `uvicorn app.main:app --reload`. Run the timeout worker in
another terminal:

```powershell
python -m app.workers.dispatch
```

`--once` performs one sweep. Compose starts this worker after backend health
becomes available. It closes expired offers and offers the next eligible marshal
every five seconds. Multiple workers use the same incident and profile locks;
PostgreSQL is required for deployment. SQLite tests do not prove row-lock races.

## Provision access on the trusted backend host

Property owners use the existing `python -m app.provision_reporter` command and
the native reporter app. Operator and marshal tokens use:

```powershell
python -m app.provision_access --role operator --subject operator-alice --property-id 1
python -m app.provision_access --role marshal --subject marshal-bob --property-id 1
```

These commands print a bearer token once. Treat it as a credential. The default
and maximum lifetime is 60 minutes; `--minutes 15` requests a shorter lifetime.
Repeated `--property-id` arguments grant an operator multiple properties.
Marshal profiles belong to one property. The marshal command creates an active
user, marshal membership and profile when missing, and rejects incompatible or
inactive existing records. It does not overwrite owner roles. The administrator
must verify responders before provisioning them.

Operator tokens grant `read write`; responder tokens grant only
`dispatch:respond`. They cannot read operator camera feeds or arbitrary incidents.
Responder requests check live user, property, profile and membership state.
Operator tokens use the existing property-claim policy and expire normally;
there is no operator refresh-token or per-token revocation service.

## Exercise the workflow

1. Sign into the reporter app with an owner account. Review a detection or submit
   a manual report, then explicitly confirm it.
2. Open `backend/dashboard` with `npm run dev`. Enter an operator token when
   prompted. Open Events or Alerts, then the incident details.
3. Open `/?mode=marshal` on the responder's browser, enter its token, and go on
   duty. The browser renews availability every 30 seconds. Availability older
   than 120 seconds is excluded. Closing/backgrounding the page can stop renewal.
4. Enter a dispatch reason on the incident and request a marshal. The server
   requires a real owner-confirmation audit record and `CONFIRMED` incident state.
5. The responder polls assignments every five seconds. Open incident details for
   the owner's description/location. Enter an update and accept, mark en route,
   mark on scene, then resolve. Only the assigned marshal can do so.
6. Verify assignment history and the incident timeline. Resolution updates the
   incident, alert projection and assignment atomically. Operator incident
   resolution also cancels active assignments in its transaction.

Offers expire after 60 seconds. Reject/timeout advances to an untried, fresh,
on-duty marshal in the same property with spare capacity. Previously attempted
marshals are excluded for that incident. If none remains, a durable operator
escalation is queued; there is no automatic emergency-service call. Cancelling
an assignment does not automatically dispatch another responder.

Mutation requests use request UUIDs and assignment versions. Retrying the same
UUID/body is safe; conflicting reuse or stale versions return HTTP 409. An
incident cannot have two active assignments. The PostgreSQL integration suite
contains concurrent-offer and cross-incident capacity tests.

## Optional notification provider

The API and timeout worker queue delivery intent. The responder portal works
through authenticated polling without a notification provider. To deliver owner,
marshal and operator notifications to an external routing service, configure:

```dotenv
NOTIFICATION_WEBHOOK_URL=https://your-provider.example/securepulse
NOTIFICATION_WEBHOOK_TOKEN=your-provider-credential
```

Then run `python -m app.workers.notifications`. In Compose, set those variables
and start `docker compose --profile notifications up -d`. No provider was
configured or contacted during repository validation.

The provider receives JSON with `notification_id`, `kind`, `property_id`,
`incident_id`, and `payload`, plus bearer authorization and an `Idempotency-Key`.
Its routing must honor the audience (`property_owner`, `marshal`, or `operator`)
and property ID. `MARSHAL_OFFER` also identifies its assignment, marshal profile
and expiry. It must not treat owner review as dispatch authorization. A 2xx
response acknowledges acceptance; optional `X-Delivery-ID` is persisted.

Delivery is at least once. The provider must deduplicate the idempotency key:
a crash after provider acceptance and before database commit can cause a retry.
HTTP/network failures retry with exponential delay starting at five seconds,
capped at one hour. Permanent 4xx responses (except 408/429) and eight failed
attempts become `DEAD_LETTER`. Obsolete/expired marshal offers are cancelled
before delivery. The worker does not follow redirects or log provider bodies.
Production worker configuration requires HTTPS.

Inspect `notification_outbox` and `notification_attempts` for status, retry time,
safe error codes and provider receipts. Dead letters require operator diagnosis;
there is currently no administrative redrive UI. A successful provider acceptance
does not prove delivery to a phone. SMS, native push and background/terminated
mobile delivery require an actual downstream provider integration.

## Evidence and video

Operator evidence access uses a 60-second grant plus the current bearer token
and property authorization. Browser media is fetched with authorization and
displayed through a temporary object URL. Frigate evidence is always proxied by
source event ID; old latest-camera snapshot references are resolved through
their associated event. Local file evidence additionally needs `EVIDENCE_ROOT`.

The pinned Frigate 0.13 configuration uses its supported `FRIGATE_` stream
substitution and built-in WebRTC candidate injection. The upstream implementation
is documented in the [versioned go2rtc configuration generator](https://github.com/blakeblackshear/frigate/blob/v0.13.2/docker/main/rootfs/usr/local/go2rtc/create_config.py).
The Compose config mounts `/config/config.yml`, stores its database in a named
volume and enables the built-in security engine by default.

Configure `RTSP_STREAM_URL` for your camera, or publish an H.264 sample to
`rtsp://localhost:8554/live`. For example, with FFmpeg installed:

```powershell
ffmpeg -re -stream_loop -1 -i sample.mp4 -an -c:v libx264 -preset ultrafast -tune zerolatency -pix_fmt yuv420p -f rtsp -rtsp_transport tcp rtsp://localhost:8554/live
```

This requires your own sample file and does not establish detection accuracy.
For remote devices, `FRIGATE_WEBRTC_CANDIDATE` must use a reachable Docker-host
address and the published WebRTC port (default 8556). Broker, PostgreSQL and
Frigate's unauthenticated management port are bound to host loopback in the
development stack. An exposed production broker needs authentication/TLS/ACLs.
