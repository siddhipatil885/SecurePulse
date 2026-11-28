# SecurePulse

SecurePulse connects Frigate camera detections to property-scoped incident review
and an explicitly requested marshal response workflow.

- [Backend setup](backend/README.md)
- [Operator dashboard and responder portal](backend/dashboard/README.md)
- [Reporter mobile app](mobile/reporter-app/README.md)
- [Dispatch and notification operations](docs/runbooks/dispatch.md)
- [Current implementation and remaining work](docs/status/implementation-2026-11-28.md)

The reports under `docs/repository-audit/` describe the October 13 repository
snapshot. They are historical evidence, not the current feature inventory.

The current workflow is detection → owner review in the reporter app → explicit
owner confirmation → operator dispatch → responder acceptance, travel, arrival,
and resolution. Raw detections never dispatch responders automatically.

For local development, start the backend as described in its README and run
`npm ci` followed by `npm run dev` in `backend/dashboard`. The dashboard proxies
`/api` to `http://localhost:8000`. Authenticated deployments require a short-lived
operator token; the responsive responder portal is available at `/?mode=marshal`.

The Compose stack in `backend/deployment` is for local development. Its RTSP
relay needs a real camera or a published sample stream; it does not generate
video or people automatically. The remaining live-stack and device validation
is listed in the current implementation report.
