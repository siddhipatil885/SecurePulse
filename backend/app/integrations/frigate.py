"""Frigate MQTT adapter and payload parser."""

import asyncio
import hashlib
import json
import logging
import math
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt import MQTTException
from paho.mqtt.client import MQTTMessage

from app.core.config import Settings, get_settings
from app.domain.events import DetectionEvent
from app.services.snapshot_selection import snapshot_selection, valid_frame_time

logger = logging.getLogger(__name__)


class FrigatePayloadError(ValueError):
    """Raised when a Frigate event cannot be normalized."""


class FrigateEventParser:
    """Convert Frigate MQTT event payloads into internal detection events."""

    _supported_lifecycle_events = {"new", "update", "end"}

    def parse(self, payload: bytes | str | dict[str, Any]) -> DetectionEvent:
        data = self._decode_payload(payload)
        lifecycle = data.get("type")
        if lifecycle not in self._supported_lifecycle_events:
            raise FrigatePayloadError("unsupported Frigate event type")

        event = data.get("after")
        if not isinstance(event, dict):
            raise FrigatePayloadError("Frigate event is missing an after object")

        source_event_id = self._required_string(event, "id")
        camera = self._required_string(event, "camera")
        object_type = self._required_string(event, "label")
        confidence = event.get("top_score")
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not math.isfinite(confidence)
            or not 0 <= confidence <= 1
        ):
            raise FrigatePayloadError("Frigate event has no valid top_score")

        # A Frigate event's start time is stable across updates. Preserve it
        # as the incident timestamp, but retain a separate observation time
        # for the live tracker below.
        event_time = event.get("end_time") if lifecycle == "end" else None
        if event_time is None:
            event_time = event.get("start_time", event.get("timestamp"))
        timestamp = self._parse_timestamp(event_time)
        
        # Preserve bounding box as [x1, y1, x2, y2] and tracking metadata
        ingested_at = datetime.now(timezone.utc)
        metadata = {
            "source_system": "frigate",
            "event_phase": lifecycle,
            "occurred_at": timestamp.isoformat(),
            "ingested_at": ingested_at.isoformat(),
            "lifecycle": lifecycle,
            "revision": hashlib.sha256(
                json.dumps(event, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
            ).hexdigest(),
            "zones": event.get("zones", []),
            "has_snapshot": event.get("has_snapshot") is True,
            "has_clip": event.get("has_clip") is True,
            "observed_at": ingested_at.isoformat(),
        }
        selected_snapshot = snapshot_selection(event.get("snapshot"))
        if selected_snapshot:
            metadata["snapshot"] = selected_snapshot
        if valid_frame_time(event.get("frame_time")):
            metadata["frame_time"] = event["frame_time"]
        if isinstance(event.get("face_visible"), bool):
            metadata["face_visible"] = event["face_visible"]
        
        # Extract bounding box if present
        if "box" in event and isinstance(event["box"], (list, tuple)) and len(event["box"]) == 4:
            box = event["box"]
            if all(
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
                for value in box
            ):
                metadata["bounding_box"] = list(box)
        for field in ("frame_width", "frame_height"):
            if isinstance(event.get(field), (int, float)):
                metadata[field] = event[field]
        
        # Extract optional tracking fields
        event_data = event.get("data")
        if "path_data" in event:
            metadata["path_data"] = event["path_data"]
        elif isinstance(event_data, dict) and "path_data" in event_data:
            metadata["path_data"] = event_data["path_data"]
        if isinstance(event_data, dict) and isinstance(event_data.get("face_visible"), bool):
            metadata["face_visible"] = event_data["face_visible"]
        if "start_time" in event:
            metadata["start_time"] = event["start_time"]
        if "end_time" in event:
            metadata["end_time"] = event["end_time"]
        if "current_zones" in event:
            metadata["current_zones"] = event["current_zones"]
        if "entered_zones" in event:
            metadata["entered_zones"] = event["entered_zones"]
        if "current_estimated_speed" in event:
            metadata["current_estimated_speed"] = event["current_estimated_speed"]
        if "velocity_angle" in event:
            metadata["velocity_angle"] = event["velocity_angle"]
        if "motionless_count" in event:
            metadata["motionless_count"] = event["motionless_count"]
        if "position_changes" in event:
            metadata["position_changes"] = event["position_changes"]
        if "pending_loitering" in event:
            metadata["pending_loitering"] = event["pending_loitering"]
        if "max_severity" in event:
            metadata["max_severity"] = event["max_severity"]
        if "score" in event and isinstance(event["score"], (int, float)):
            metadata["score"] = event["score"]
        if "computed_score" in event and isinstance(event["computed_score"], (int, float)):
            metadata["computed_score"] = event["computed_score"]
        
        return DetectionEvent(
            source="frigate",
            source_event_id=source_event_id,
            camera=camera,
            object_type=object_type,
            confidence=confidence,
            timestamp=timestamp,
            metadata=metadata,
        )

    @staticmethod
    def _decode_payload(payload: bytes | str | dict[str, Any]) -> dict[str, Any]:
        if isinstance(payload, bytes):
            try:
                payload = payload.decode("utf-8")
            except UnicodeDecodeError as error:
                raise FrigatePayloadError("Frigate payload is not valid UTF-8") from error
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError as error:
                raise FrigatePayloadError("Frigate payload is not valid JSON") from error
        if not isinstance(payload, dict):
            raise FrigatePayloadError("Frigate payload must be a JSON object")
        return payload

    @staticmethod
    def _required_string(event: dict[str, Any], key: str) -> str:
        value = event.get(key)
        if not isinstance(value, str) or not value.strip():
            raise FrigatePayloadError(f"Frigate event is missing {key}")
        return value.strip()

    @staticmethod
    def _parse_timestamp(value: Any) -> datetime:
        if isinstance(value, (int, float)):
            if isinstance(value, bool) or not math.isfinite(value):
                raise FrigatePayloadError("Frigate timestamp is invalid")
            try:
                return datetime.fromtimestamp(value, tz=timezone.utc)
            except (OverflowError, OSError, ValueError) as error:
                raise FrigatePayloadError("Frigate timestamp is invalid") from error
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as error:
                raise FrigatePayloadError("Frigate timestamp is invalid") from error
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        raise FrigatePayloadError("Frigate event has no valid timestamp")


class FrigateClient:
    """Resilient MQTT client that delivers normalized Frigate detections."""

    def __init__(
        self,
        on_detection: Callable[[DetectionEvent], None] | None = None,
        settings: Settings | None = None,
        parser: FrigateEventParser | None = None,
        inbox_persister: Callable[[str, bytes], Any] | None = None,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.on_detection = on_detection
        self.parser = parser or FrigateEventParser()
        self.inbox_persister = inbox_persister
        self.loop = loop

        client_kwargs: dict[str, Any] = {
            "client_id": self.settings.mqtt_client_id,
            "clean_session": self.settings.mqtt_clean_session,
        }
        # Paho MQTT 2.x deprecates callback API v1. Keep the fallback for
        # the project's supported 1.x releases, which do not expose this enum.
        if hasattr(mqtt, "CallbackAPIVersion"):
            client_kwargs["callback_api_version"] = mqtt.CallbackAPIVersion.VERSION2
            client_kwargs["manual_ack"] = self.settings.mqtt_manual_ack
        self.client = mqtt.Client(**client_kwargs)
        if hasattr(self.client, "manual_ack_set") and self.settings.mqtt_manual_ack:
            try:
                self.client.manual_ack_set(True)
            except Exception:
                pass

        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        if self.settings.mqtt_username and self.settings.mqtt_password:
            self.client.username_pw_set(self.settings.mqtt_username, self.settings.mqtt_password)
        self.client.reconnect_delay_set(
            min_delay=self.settings.mqtt_reconnect_min_delay,
            max_delay=self.settings.mqtt_reconnect_max_delay,
        )
        self._connected = False
        self.last_event_at: datetime | None = None
        self.invalid_message_count = 0
        self.delivery_failure_count = 0

    @property
    def connected(self) -> bool:
        return self._connected

    def start(self) -> bool:
        """Start the background MQTT loop and allow it to reconnect."""

        try:
            self.client.connect_async(
                self.settings.mqtt_host,
                self.settings.mqtt_port,
                keepalive=60,
            )
            self.client.loop_start()
            return True
        except (OSError, MQTTException) as error:
            logger.warning("Unable to connect to Frigate MQTT", extra={"error": str(error)})
            return False

    def stop(self) -> None:
        """Stop the MQTT loop and disconnect cleanly."""

        if self._connected:
            self.client.disconnect()
        self.client.loop_stop()
        self._connected = False

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: dict[str, Any],
        reason_code: Any,
        properties: Any = None,
    ) -> None:
        if reason_code == 0:
            self._connected = True
            client.subscribe(self.settings.frigate_mqtt_topic, qos=self.settings.mqtt_qos)
            logger.info(
                "Connected to Frigate MQTT",
                extra={
                    "qos": self.settings.mqtt_qos,
                    "client_id": self.settings.mqtt_client_id,
                    "clean_session": self.settings.mqtt_clean_session,
                },
            )
        else:
            logger.warning(
                "Frigate MQTT connection rejected",
                extra={"result_code": str(reason_code)},
            )

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        disconnect_flags_or_reason_code: Any,
        reason_code: Any = None,
        properties: Any = None,
    ) -> None:
        self._connected = False
        result_code = (
            disconnect_flags_or_reason_code
            if reason_code is None
            else reason_code
        )
        if result_code != 0:
            logger.warning(
                "Disconnected from Frigate MQTT",
                extra={"result_code": str(result_code)},
            )

    def _on_message(self, client: mqtt.Client, userdata: Any, message: MQTTMessage) -> None:
        self.last_event_at = datetime.now(timezone.utc)

        def _send_manual_ack() -> None:
            if self.settings.mqtt_manual_ack and hasattr(client, "ack"):
                try:
                    if isinstance(getattr(message, "mid", None), int) and isinstance(getattr(message, "qos", None), int):
                        client.ack(message.mid, message.qos)
                    else:
                        client.ack(message)
                except TypeError:
                    if hasattr(message, "mid") and hasattr(message, "qos"):
                        client.ack(message.mid, message.qos)
                    else:
                        raise
                except Exception:
                    logger.exception("Failed to send manual MQTT PUBACK")

        if self.inbox_persister is not None:
            persisted_or_ack = False
            try:
                if asyncio.iscoroutinefunction(self.inbox_persister):
                    try:
                        running_loop = asyncio.get_running_loop()
                    except RuntimeError:
                        running_loop = None

                    if running_loop is not None and running_loop is self.loop:
                        task = self.loop.create_task(
                            self.inbox_persister(message.topic, message.payload)
                        )
                        def _ack_when_done(t: asyncio.Task[Any]) -> None:
                            try:
                                if t.result():
                                    _send_manual_ack()
                            except Exception:
                                pass
                        task.add_done_callback(_ack_when_done)
                        return
                    elif self.loop is not None and self.loop.is_running():
                        future = asyncio.run_coroutine_threadsafe(
                            self.inbox_persister(message.topic, message.payload),
                            self.loop,
                        )
                        persisted_or_ack = future.result(timeout=15.0)
                    else:
                        persisted_or_ack = asyncio.run(
                            self.inbox_persister(message.topic, message.payload)
                        )
                else:
                    persisted_or_ack = bool(self.inbox_persister(message.topic, message.payload))
            except Exception as error:
                self.delivery_failure_count += 1
                logger.error(
                    "Inbox persistence failed; message will not be acknowledged",
                    extra={"topic": message.topic, "error": str(error)},
                    exc_info=True,
                )
                return

            if persisted_or_ack:
                _send_manual_ack()
            return

        # Legacy fallback when inbox_persister is not configured
        try:
            detection = self.parser.parse(message.payload)
            if self.on_detection:
                self.on_detection(detection)
            _send_manual_ack()
        except Exception:
                    pass
        except (FrigatePayloadError, ValueError) as error:
            self.invalid_message_count += 1
            logger.warning("Rejected malformed Frigate event", extra={"error": str(error)})
            if self.settings.mqtt_manual_ack and hasattr(client, "ack"):
                try:
                    client.ack(message)
                except Exception:
                    pass
        except Exception:
            self.delivery_failure_count += 1
            logger.exception("Failed to deliver Frigate detection")
