# SecurePulse — P2 MQTT Test Stabilization & Operator DLQ Management UI

## 1. Overview

This milestone builds on the merged P0 camera/remote-access infrastructure and P1 durable MQTT inbox (`70dce05`) with two focused improvements:

1. **Deterministic Async MQTT Test Stabilization**: Replaced arbitrary `asyncio.sleep(0.05)` delays in `backend/tests/test_mqtt_reliability.py` with `_await_pending_tasks()`, which awaits all background tasks created by `FrigateClient._on_message()` and flushes done callbacks cleanly.
2. **Operator Dashboard MQTT Inbox & Dead-Letter Queue (DLQ) Interface**: Added property-scoped inbox listing APIs, an owner-only dashboard management view (`MqttInboxPanel.tsx`), and resolved the remaining `oxlint` warnings in `OperatorWorkspace.tsx`.

---

## 2. New & Updated Backend Endpoints

### 2.1 Admin API (`backend/app/api/frigate.py`)
- **`GET /api/v1/frigate/inbox`** (`require_scope("admin")`):
  - Paginated listing (`page >= 1`, `1 <= page_size <= 100`) of `mqtt_event_inbox` rows ordered by `received_at DESC, id DESC`.
  - Optional filters: `property_id`, `status`, `camera_name`, `received_from`, `received_to`.
  - Property scoping: Principals with `principal.property_ids is not None` are restricted to their authorized properties and receive `403 Forbidden` if requesting an unauthorized `property_id`. System-wide admins (`principal.property_ids is None`) may query across all properties.
  - Safe serialization via `MQTTInboxService.serialize_item()`: omits raw `payload` bytes/JSON and truncates `last_error` to 500 characters; never exposes credentials or secrets.
- **`GET /api/v1/frigate/mqtt-metrics`** (`require_scope("read")`):
  - Updated `inbox_counts` to respect `principal.property_ids` scoping when present.

### 2.2 Dashboard Session API (`backend/app/api/dashboard.py`)
Dashboard users authenticate via HTTP-only session cookies (`current_user` + `PropertyMembership`). All dashboard MQTT endpoints enforce `require_property_owner` (`membership.role == "owner"`), returning `403 Forbidden` to `dispatcher` and `reporter` roles:
- **`GET /api/v1/dashboard/properties/{property_id}/mqtt/metrics`**: Returns service status, in-memory ingestion/processing metrics, and property-scoped `inbox_counts`.
- **`GET /api/v1/dashboard/properties/{property_id}/mqtt/inbox`**: Paginated listing (`page`, `page_size <= 100`, `status`, `camera_name`, `received_from`, `received_to`) scoped strictly to `property_id`.
- **`POST /api/v1/dashboard/properties/{property_id}/mqtt/inbox/{inbox_id}/replay`**: Resets a single `DEAD_LETTER` item belonging to `property_id` to `PENDING` (`retry_count = 0`). Returns `403 Forbidden` for cross-property items and `404 Not Found` if missing or not in `DEAD_LETTER`.
- **`POST /api/v1/dashboard/properties/{property_id}/mqtt/inbox/replay-dead-letters`**: Bulk-resets `DEAD_LETTER` items belonging strictly to `property_id` to `PENDING`.

---

## 3. Dashboard Functionality (`MqttInboxPanel.tsx`)

- **Access Control**: Visible in `Dashboard.tsx` (`MQTT Inbox` tab) **only** when `property.role === 'owner'`. Non-owners (`dispatcher`, `reporter`) never see the tab or replay controls.
- **Reliability Overview**: Displays live property-scoped counts for `PENDING`, `PROCESSING`, `RETRY_SCHEDULED`, and `DEAD_LETTER`, plus `messages_failed`, `messages_persisted`, `messages_processed`, `messages_duplicate`, and average ingestion/processing latencies.
- **Inbox & DLQ Inspection**: Paginated table (20 items/page) showing inbox ID, `source_event_id`, `event_phase`, `camera_name`, `topic`, `status`, `received_at`, `retry_count / max_retries`, and safe error details (`error_reason`, `last_error`), with status and camera filters plus loading, empty, and error states.
- **Replay Operations**:
  - Individual `Replay` button on `DEAD_LETTER` rows.
  - Bulk `Replay all dead letters` button with an explicit inline two-step confirmation bar to prevent accidental duplicate submissions.
  - Buttons disable during in-flight requests and surface clear status/error feedback.

---

## 4. Lint Cleanup (`OperatorWorkspace.tsx`)

Resolved the two pre-existing `oxlint` warnings without rule suppression:
- **`react/set-state-in-effect`**: Removed synchronous `setChatMessages([])` inside `useEffect`; derived `chatAssignmentId` during render so chat polling only runs when an active assignment is present.
- **`react-hooks/exhaustive-deps`**: Simplified the effect dependency array to `[path, chatAssignmentId]`.

---

## 5. Known Limitations

- **DB-Derived Property Metrics**: For property-scoped principals and dashboard property owners, `metrics` (`messages_persisted`, `messages_processed`, `messages_failed`, `messages_dead_letter`, `average_processing_latency_ms`) is derived strictly from persisted `mqtt_event_inbox` rows for the authorized property, preventing cross-tenant leakage of process-wide counters (`messages_received`, `messages_duplicate`, `reconnect_count` are exposed only to system-wide administrators).
- **Forensic Retention**: `mqtt_event_inbox.property_id` still uses `ON DELETE CASCADE` (scheduled for a future forward migration).
- **Upstream Frigate QoS**: Upstream Frigate publishes at QoS 0; durability protects the Mosquitto-to-Backend-to-PostgreSQL boundary.
- **Browser Playwright Suite**: Playwright browser binaries are not installed in the local Windows environment; UI API integration was verified via Node unit tests (`mqttInboxApi.test.mjs`), TypeScript (`tsc -b`), Vite build, and `oxlint`, while backend authorization was verified via `pytest`.
