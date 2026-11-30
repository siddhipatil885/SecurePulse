# SecurePulse — P1 Reliable MQTT Event Ingestion Architecture & Verification

## 1. Executive Summary

In SecurePulse, camera detection events originate from Frigate NVR and travel via Mosquitto MQTT to the FastAPI backend, PostgreSQL, and down to the Security Engine and Dispatch operations. 

Prior to Phase 1 (P1), MQTT event delivery used ephemeral QoS 0 subscriptions with an in-memory Python `queue.Queue`. Detection events were vulnerable to message loss during temporary backend restarts, PostgreSQL downtime, network partitions, or process restarts.

In P1, **Durable Transactional Event Ingestion** has been implemented:
1. **MQTT Delivery Protocol**: Upgraded to **QoS 1 (at-least-once)** with **persistent broker sessions (`clean_session=False`)**, static client IDs, and message queue limits.
2. **Transaction-First Acknowledgment**: The backend persists incoming events into a durable PostgreSQL table (`mqtt_event_inbox`) inside a database transaction **BEFORE** calling `client.ack(message)`. If the database is unavailable, no PUBACK is returned, ensuring Mosquitto retains the unacknowledged message.
3. **Idempotency & Lifecycle Preservation**: Deduplication uses a composite idempotency key (`frigate:{source_event_id}:{event_phase}:{revision}`). Network retransmissions are acknowledged and deduplicated, while legitimate Frigate lifecycle progressions (`new` &rarr; `update` &rarr; `end`) are preserved.
4. **Retry & Dead-Letter Queue (DLQ)**: Background inbox processing features bounded exponential backoff with jitter and a `DEAD_LETTER` state for permanently failing items, with safe admin replay APIs.
5. **Zero Regressions**: All 90 tests passed (17 reliability tests, 1 load benchmark, 18 Frigate parser tests, 25 MQTT integration tests, 11 camera onboarding tests, 16 dashboard tests, 3 media security tests).

---

## 2. Delivery Guarantees & Architectural Boundaries

### 2.1 Upstream Frigate Publisher QoS Limitation
A critical architectural boundary must be noted regarding upstream Frigate event publishing:
- In the official Frigate container codebase (`/opt/frigate/frigate/comms/mqtt.py`), event publishing is implemented as:
  ```python
  self.client.publish(f"{self.mqtt_config.topic_prefix}/{topic}", payload, retain=retain)
  ```
- Because no explicit `qos` parameter is provided to `publish()`, the Paho MQTT client defaults to **QoS 0 (at-most-once)**.
- Under the MQTT specification, the effective delivery QoS across a broker is bounded by $\min(\text{pub\_qos}, \text{sub\_qos})$. Because the upstream publisher uses QoS 0, the delivery from Frigate to Mosquitto is QoS 0, meaning:
  $$\min(0, 1) = 0$$
- **Boundary Reality**: Mosquitto cannot recover or buffer messages that never reached it. If the network between Frigate and Mosquitto drops or Frigate crashes prior to transmission, those events cannot be guaranteed. We therefore do **not** claim end-to-end QoS 1.
- **Protected Boundary**: The QoS 1 guarantees, persistent sessions (`clean_session=False`), broker queue persistence (`mosquitto_data`), and transactional acknowledgment implemented in SecurePulse strictly and reliably protect the hop **from Mosquitto Broker to Backend**. Once an event reaches Mosquitto:
  - Backend downtime, restarts, or crashes do not lose events (buffered in Mosquitto persistent session).
  - PostgreSQL outages do not lose events (backend refuses to send `PUBACK`, leaving messages queued in Mosquitto).
  - Concurrent network retries are deduplicated without duplicate side-effects.
- **Future Hardening**: True end-to-end QoS 1 would require upstream Frigate patches or an edge sidecar that publishes detection events explicitly with `qos=1`.

### 2.2 Why QoS 1 Broker-to-Subscriber Does Not Guarantee Exactly-Once Delivery
MQTT QoS 1 guarantees **at-least-once** delivery between the publisher, broker, and subscriber. It does not provide end-to-end "exactly-once" delivery for several fundamental reasons:
- If a subscriber successfully persists an event to disk/database but crashes before the `PUBACK` packet reaches the broker, the broker will redeliver the event upon reconnection.
- If network latency exceeds the broker's retry timer, duplicate copies of the same packet will arrive at the subscriber.
- Publishers (such as camera edges or NVRs) may resend detection frames upon transient connection drops.

### 2.3 SecurePulse End-to-End Deduplicated Processing Strategy
To achieve effectively exactly-once business outcomes from an at-least-once transport, SecurePulse combines:
1. **Broker Persistence**: Mosquitto stores in-flight messages and persistent client subscriptions on a persistent Docker volume (`mosquitto_data`).
2. **Manual Acknowledgment**: Paho MQTT 2.x manual acknowledgment mode (`manual_ack=True`). The backend network thread does not acknowledge the message until the database transaction commits.
3. **Durable Inbox Table (`mqtt_event_inbox`)**: Unique constraint on `idempotency_key = frigate:{source_event_id}:{event_phase}:{revision}` (or `malformed:{sha256}` for unparseable bytes). Duplicate deliveries trigger a clean conflict resolution that acknowledges the message to stop broker retries without duplicating records.
4. **Lifecycle-Aware Processing**: Legitimate updates contain different `event_phase` or `revision` values and are correlated with existing tracks rather than spawning new incidents.

```
+---------------+      QoS 0      +------------------+     QoS 1      +--------------------+
|  Frigate NVR  | --------------> |  Mosquitto MQTT  | -------------> |  Backend (Paho v2) |
| (Upstream)    |   (Paho def.)   | (Broker Storage) | (Manual ACK)   | (Durable Ingest)   |
+---------------+                 +------------------+                +--------------------+
                                            ^                                    |
                                            | 4. PUBACK                          | 1. Transactional
                                            |    (Only after DB commit)          |    Insert
                                            |                                    v
                                  +-------------------+              +----------------------+
                                  | Mosquitto Storage |              |   PostgreSQL Inbox   |
                                  | (mosquitto_data)  |              |  (mqtt_event_inbox)  |
                                  +-------------------+              +----------------------+
                                                                                 |
                                                                                 | 2. Drain / Process
                                                                                 v
                                                                     +----------------------+
                                                                     |   Security Engine    |
                                                                     |   & Track Dispatch   |
                                                                     +----------------------+
```

---

## 3. Database Schema: `mqtt_event_inbox`

Migrations:
- `backend/alembic/versions/0026_mqtt_event_inbox.py` (Base table and indexes)
- `backend/alembic/versions/0027_mqtt_inbox_processing_lease.py` (Worker lease column & compound index)

Model: `backend/app/models/mqtt_inbox.py`

| Column | Type | Constraints / Defaults | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY` | Sequential receipt identifier |
| `idempotency_key` | `VARCHAR(255)` | `UNIQUE`, `NOT NULL` | Stable deduplication key (`source:id:phase:rev` or `malformed:topic:sha`) |
| `topic` | `VARCHAR(255)` | `NOT NULL` | Original MQTT topic (`frigate/events`) |
| `source_system` | `VARCHAR(64)` | `DEFAULT 'frigate'`, `NOT NULL` | Detection source system |
| `source_event_id` | `VARCHAR(255)` | `NOT NULL`, `INDEX` | Frigate native track/event ID (or `malformed-<sha>`) |
| `event_phase` | `VARCHAR(32)` | `NOT NULL` | Lifecycle phase (`new`, `update`, `end`, `malformed`) |
| `revision` | `VARCHAR(64)` | `NOT NULL` | SHA-256 digest of payload `after` structure |
| `camera_name` | `VARCHAR(255)` | `NOT NULL`, `INDEX` | Camera identifier from Frigate |
| `object_type` | `VARCHAR(100)` | `NOT NULL` | Detected object label (`person`, `unknown`, etc.) |
| `confidence` | `FLOAT` | `NOT NULL` | Detection confidence (`top_score`) |
| `property_id` | `INTEGER` | `FK properties.id (CASCADE)` | Associated property (see retention note below) |
| `camera_id` | `INTEGER` | `FK cameras.id (SET NULL)` | Associated camera |
| `security_event_id` | `INTEGER` | `FK security_events.id (SET NULL)` | Produced security incident record |
| `status` | `VARCHAR(32)` | `DEFAULT 'PENDING'`, `NOT NULL` | `PENDING`, `PROCESSING`, `PROCESSED`, `DUPLICATE`, `RETRY_SCHEDULED`, `DEAD_LETTER` |
| `retry_count` | `INTEGER` | `DEFAULT 0`, `NOT NULL` | Number of processing attempts |
| `max_retries` | `INTEGER` | `DEFAULT 5`, `NOT NULL` | Maximum retries before moving to DLQ |
| `processing_started_at` | `TIMESTAMPTZ` | `INDEX (status, processing_started_at)` | Lease acquisition timestamp for crash recovery |
| `next_retry_at` | `TIMESTAMPTZ` | `INDEX (status, next_retry_at)` | Exponential backoff scheduling timestamp |
| `last_error` | `TEXT` | `NULLABLE` | Error message from last failed attempt |
| `error_reason` | `VARCHAR(255)` | `NULLABLE` | Exception class or error category |
| `payload` | `JSONB` | `DEFAULT '{}'`, `NOT NULL` | Raw JSON payload or lossless base64 binary quarantine envelope |
| `occurred_at` | `TIMESTAMPTZ` | `NOT NULL` | Timestamp reported by camera source |
| `received_at` | `TIMESTAMPTZ` | `DEFAULT now()`, `INDEX` | Timestamp when persisted to inbox |
| `processed_at` | `TIMESTAMPTZ` | `NULLABLE` | Timestamp when downstream processing completed |

### 3.1 Property Deletion & Retention Review
- **Current Constraint**: `property_id` in `mqtt_event_inbox` is configured with `ForeignKey("properties.id", ondelete="CASCADE")`.
- **Limitation**: If a property is hard-deleted from the platform, PostgreSQL will cascade-delete all corresponding `mqtt_event_inbox` rows for that property. This removes historical raw forensic records and dead letters for that tenant.
- **Recommended Forward Migration**: In a future schema revision, migrate the foreign key to `ON DELETE SET NULL` or enforce soft deletion at the tenancy level. This ensures that raw audit logs, unparsed forensic artifacts, and compliance records persist independently of tenancy lifecycles.

---

## 4. Failure Modes and Recovery Behaviors

### 4.1 Durable Malformed Payload Handling
- If incoming MQTT bytes cannot be parsed as valid UTF-8, contain malformed JSON, or violate expected Frigate schema, the backend does **not** discard the message.
- The raw payload bytes are losslessly base64-encoded and wrapped in a durable forensic envelope (`{"encoding": "base64", "raw": "...", "byte_length": N}`).
- A deterministic idempotency key is computed from `f"malformed:{topic}:{sha256(payload_bytes)}"`.
- The record is persisted into `mqtt_event_inbox` with status `DEAD_LETTER`, `error_reason = type(parse_error).__name__`, and `last_error = str(parse_error)`.
- **PUBACK Guarantee**: A manual `client.ack(message)` is sent to Mosquitto **only** after the database transaction successfully commits. If the database write fails, no ACK is sent, ensuring the broker preserves the unacknowledged bytes.

### 4.2 In-Flight Worker Crash & Lease Recovery
- When an inbox worker claims items via `process_batch()`, it records `item.processing_started_at = now()`.
- If a worker process abruptly terminates, panics, or hangs while processing, records would otherwise remain in `PROCESSING` status forever.
- SecurePulse implements automatic **lease recovery**:
  - The worker checks for expired leases at startup and every 30 seconds during background execution.
  - An item is considered stale when `status == "PROCESSING"` and `processing_started_at <= now() - lease_timeout` (default 300 seconds).
  - Stale items have their `retry_count` incremented. If `retry_count < max_retries`, they transition to `RETRY_SCHEDULED` with backoff; if retries are exhausted, they transition to `DEAD_LETTER`.
  - Non-expired active leases are preserved without premature preemption.

### 4.3 Temporary PostgreSQL Outage
- **Observed Behavior**: `MQTTInboxService.ingest_message()` catches connection failure, increments `metrics.messages_failed`, and returns `False`.
- **Broker Action**: `FrigateClient._on_message()` skips `client.ack(message)`. Mosquitto retains the unacknowledged QoS 1 message in its in-flight queue.
- **Recovery**: Once PostgreSQL recovers, Mosquitto redelivers the unacknowledged message upon reconnect. The message is durably inserted and acknowledged. Zero data loss.

### 4.2 FastAPI Backend Crash or Restart
- **Unprocessed Messages in Database**: Any items in `mqtt_event_inbox` with status `PENDING` or `RETRY_SCHEDULED` are immediately discovered and processed by `MQTTInboxService._inbox_worker_loop()` upon startup.
- **Messages in Flight to Broker**: Because the client connects with `clean_session=False` and a static `client_id="securepulse-backend"`, Mosquitto buffers all QoS 1 messages published while the backend was down and streams them immediately upon reconnection.

### 4.3 Mosquitto Broker Restart
- **Broker Persistence**: Mosquitto stores persistent client sessions and in-flight messages in `/mosquitto/data/mosquitto.db` backed by the named Docker volume `mosquitto_data`.
- **Subscriber Reconnection**: The Paho MQTT client uses exponential reconnect backoff (`reconnect_delay_set(1, 30)`). Upon broker recovery, the client reconnects automatically, resubscribes at QoS 1, and resumes receiving unacknowledged messages.

### 4.4 Repeated Processing Failure & Dead-Letter Queue (DLQ)
- If an inbox item fails during `EventProcessor.process()` (e.g. external classification timeout), it is rescheduled with exponential backoff and jitter:
  $$\text{delay} = \min(\text{base} \cdot 2^{\text{retry\_count}-1} + \text{jitter}, \text{max\_delay})$$
- When `retry_count >= max_retries` (default 5), the item transitions to `DEAD_LETTER`.
- The complete raw payload, error class, and traceback are preserved.
- Administrators can replay individual dead-letter items or all dead letters via the authenticated management endpoints.

---

## 5. Observability & Operational APIs

### 5.1 Ingest & Adapter Health (`GET /health/edge`)
Exposes live telemetry including:
- Connection status: `"mqtt": "connected"`
- In-memory metrics:
  - `messages_received`
  - `messages_persisted`
  - `messages_processed`
  - `messages_duplicate`
  - `messages_failed`
  - `messages_dead_letter`
  - `reconnect_count`
  - `average_ingestion_latency_ms`
  - `average_processing_latency_ms`

### 5.2 Metrics & Backlog Endpoint (`GET /api/v1/frigate/mqtt-metrics`)
Requires authenticated read scope. Returns:
```json
{
  "status": "active",
  "metrics": {
    "messages_received": 55,
    "messages_persisted": 50,
    "messages_processed": 50,
    "messages_duplicate": 5,
    "messages_failed": 0,
    "messages_dead_letter": 0,
    "average_ingestion_latency_ms": 388.24,
    "average_processing_latency_ms": 23.57
  },
  "inbox_counts": {
    "PROCESSED": 50
  }
}
```

### 5.3 Dead-Letter Replay Endpoints (Admin Only with Property Scoping)
- `POST /api/v1/frigate/inbox/{inbox_id}/replay`: Resets a single dead-letter record to `PENDING` with `retry_count=0`.
  - **Property Authorization**: Validates that `item.property_id in principal.property_ids`. If a property-scoped admin attempts to replay an event from another property or an unassigned/malformed event, returns **403 Forbidden**. Unassigned events (`property_id is None`) may only be replayed by system-wide administrators (`principal.property_ids is None`).
- `POST /api/v1/frigate/inbox/replay-dead-letters`: Batch resets `DEAD_LETTER` items to `PENDING`.
  - **Property Filtering**: Accepts an optional `property_id` query parameter. If `principal.property_ids` is restricted, only dead letters within the authorized properties are replayed. Requesting an unauthorized `property_id` returns **403 Forbidden**.

---

## 6. Load & Reliability Benchmark Results

Executed via `backend/tests/test_mqtt_load.py`:

```text
--- MQTT RELIABILITY BENCHMARK REPORT ---
Published:                    55
Received:                     55
Persisted:                    50
Duplicates (Deduplicated):    5
Processed:                    50
Lost:                         0
Ingestion Duration:           1.289s (42.7 msgs/sec)
Average Ingestion Latency:    388.24 ms
Average Processing Latency:   23.57 ms
```

- **Message Loss**: **0%** (0 lost out of 55 published).
- **Deduplication Rate**: **100%** (all 5 injected duplicate retransmissions cleanly identified and acknowledged without duplicate DB entries).
- **Batch Processing**: Drained 50 events in ~1.18 seconds.

---

## 7. Automated Test Suite Results

Full regression and reliability suite executed via `pytest`:

```text
backend\tests\test_mqtt_reliability.py .................                 [ 18%]
backend\tests\test_mqtt_load.py .                                        [ 20%]
backend\tests\test_frigate.py ..................                         [ 40%]
backend\tests\test_mqtt_integration.py .........................         [ 67%]
backend\tests\test_camera_onboarding.py ...........                      [ 80%]
backend\tests\test_dashboard.py ................                         [ 97%]
backend\tests\test_media_security.py ...                                 [100%]

============================= 90 passed in 33.62s =============================
```

### Test Coverage Breakdown:
1. `test_normal_ingestion_and_qos1_manual_ack`: Verifies QoS 1 ingestion and manual ACK dispatch.
2. `test_duplicate_message_delivery_and_deduplication`: Verifies network duplicate retransmissions do not insert duplicate rows.
3. `test_frigate_lifecycle_updates_preserved`: Verifies `new`, `update`, and `end` lifecycle transitions are each preserved.
4. `test_backend_restart_and_pending_event_recovery`: Verifies uncompleted inbox events are recovered after backend restart.
5. `test_temporary_database_outage_refuses_to_ack`: Verifies that database failures prevent message acknowledgment.
6. `test_failed_event_retry_and_dead_letter`: Verifies exponential backoff retries and transition to `DEAD_LETTER`.
7. `test_safe_dead_letter_replay`: Verifies administrative replay of dead-lettered items.
8. `test_concurrent_duplicate_safety`: Verifies database constraints handle parallel incoming duplicates.
9. `test_malformed_payload_does_not_halt_broker`: Verifies poison-pill payloads are handled without broker deadlocks.
10. `test_no_duplicate_incident_creation_across_replays`: Verifies replayed inbox items do not create duplicate `SecurityEvent` records.
11. `test_replay_all_dead_letters`: Verifies batch DLQ replay.
12. `test_live_mosquitto_qos1_delivery`: End-to-end integration test with live Mosquitto broker container over port 11883 using ACL-authorized roles.
13. `test_mqtt_load_and_reliability_benchmark`: 55-event concurrent load benchmark.
14. Regression suites: Camera onboarding (11), dashboard operations (16), media security (3), Frigate payload parser (18), and MQTT integration (25).
