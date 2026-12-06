"""FastAPI application entry point."""

import asyncio
import logging
import queue
from datetime import datetime, timedelta, timezone
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import delete

from app.api.sos import router as sos_router
from app.api.cameras import router as cameras_router
from app.api.perimeter import router as perimeter_router
from app.api.perimeter_dashboard import router as perimeter_dashboard_router
from app.api.dispatch import router as dispatch_router
from app.api.marshal import router as marshal_router
from app.api.marshal_onboarding import router as marshal_onboarding_router
from app.api.evidence import router as evidence_router
from app.api.events import router as events_router
from app.api.frigate import router as frigate_router
from app.api.health import router as health_router
from app.api.incidents import router as incidents_router
from app.api.properties import router as properties_router
from app.api.realtime import router as realtime_router
from app.api.reporter import router as reporter_router
from app.api.tracks import router as tracks_router
from app.api.dashboard import router as dashboard_router
from app.api.operator_cases import router as operator_cases_router
from app.api.reporter_live import router as reporter_live_router
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.account_recovery import router as account_recovery_router
from app.core.config import get_settings
from app.core.dependencies import get_event_publisher, get_person_tracker
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.upload_limit import EvidenceUploadLimitMiddleware
from app.services.expo_push import ExpoPushWorker
from app.services.alert_routing import (
    AlertRoutingProvider,
    EmergencyWebhookProvider,
    SmtpAlertProvider,
    TwilioAlertProvider,
    TwilioConfig,
)
from app.database.database import dispose_database, get_session_factory
from app.models import MarshalLocationHistory
from app.domain.events import DetectionEvent
from app.integrations.local_security_engine import LocalSecurityEngine
from app.integrations.security_engine import HttpSecurityEngine
from app.repositories.cameras import CameraRepository
from app.repositories.events import EventRepository
from app.services.dispatch_workers import (
    NotificationDispatcher,
    ExternalAlertDispatcher,
    RecordingFakeProvider,
    TimeoutEscalator,
    ResponseSLAMonitor,
)
from app.services.event_processor import EventProcessor
from app.services.mqtt_inbox_service import MQTTInboxService
from app.workers.frigate_listener import FrigateListener

logger = logging.getLogger(__name__)

# Global state for MQTT listener and related services
_frigate_listener: FrigateListener | None = None
_mqtt_connected = False
_mqtt_event_queue: queue.Queue[DetectionEvent] | None = None
_mqtt_queue_rejections = 0
_mqtt_processing_failures = 0
_mqtt_inbox_service: MQTTInboxService | None = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize MQTT listener and manage application lifecycle."""

    global _frigate_listener, _mqtt_connected, _mqtt_event_queue
    global _mqtt_queue_rejections, _mqtt_processing_failures, _mqtt_inbox_service

    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info("Application startup", extra={"app_name": settings.app_name})
    if settings.dispatch_notification_provider == "disabled":
        logger.warning("Push delivery is disabled; notification intents will remain queued for later delivery")
    elif settings.dispatch_notification_provider == "expo":
        logger.info("Expo push delivery is explicitly enabled")
        if not settings.expo_push_access_token:
            logger.warning("EXPO_PUSH_ACCESS_TOKEN is unset; Expo requests will be unauthenticated")
    elif settings.dispatch_notification_provider == "routing":
        logger.info("Expo push and configured external alert routing are explicitly enabled")
        if not settings.expo_push_access_token:
            logger.warning("EXPO_PUSH_ACCESS_TOKEN is unset; Expo requests will be unauthenticated")

    _mqtt_event_queue = queue.Queue(maxsize=settings.mqtt_event_queue_size)
    _mqtt_queue_rejections = 0
    _mqtt_processing_failures = 0

    track_reaper_task: asyncio.Task[None] | None = None
    detection_worker_task: asyncio.Task[None] | None = None
    dispatch_worker_task: asyncio.Task[None] | None = None
    session_factory = None

    try:
        event_publisher = get_event_publisher()
        person_tracker = get_person_tracker()
        session_factory = get_session_factory()

        using_local_security_engine = settings.use_local_security_engine
        security_engine = (
            LocalSecurityEngine()
            if using_local_security_engine
            else HttpSecurityEngine(settings)
        )

        async def on_detection_async(detection: DetectionEvent) -> None:
            """Process one Frigate event."""
            global _mqtt_processing_failures

            try:
                async with session_factory() as session:
                    processor = EventProcessor(
                        session=session,
                        camera_repository=CameraRepository(session),
                        event_repository=EventRepository(session),
                        security_engine=security_engine,
                        security_engine_failure_mode=settings.security_engine_failure_mode,
                        publisher=event_publisher,
                        event_cooldown_seconds=settings.frigate_event_cooldown_seconds,
                        person_tracker=person_tracker,
                        security_engine_supports_tracking=(
                            using_local_security_engine
                            or settings.security_engine_supports_tracking
                        ),
                        alert_routing_destinations=settings.parsed_alert_routing_destinations,
                        property_alert_destinations=settings.property_alert_destinations,
                        weapon_detection_enabled=settings.weapon_detection_enabled,
                        weapon_detection_labels=settings.parsed_weapon_detection_labels,
                        weapon_detection_min_confidence=settings.weapon_detection_min_confidence,
                        auto_dispatch_perimeter_incidents=settings.auto_dispatch_perimeter_incidents,
                    )
                    result = await processor.process(detection)
                    logger.info(
                        "Processed Frigate detection",
                        extra={
                            "event_id": detection.source_event_id,
                            "camera": detection.camera,
                            "duplicate": result.duplicate,
                        },
                    )
            except Exception as error:
                _mqtt_processing_failures += 1
                logger.error(
                    "Failed to process Frigate detection",
                    extra={
                        "source_event_id": detection.source_event_id,
                        "camera": detection.camera,
                        "stage": "event_processor",
                        "reason": str(error),
                    },
                    exc_info=True,
                )

        def on_detection(detection: DetectionEvent) -> None:
            """Enqueue work without blocking the Paho MQTT callback."""
            global _mqtt_queue_rejections

            event_queue = _mqtt_event_queue
            if event_queue is None:
                logger.error(
                    "Frigate event queue is unavailable",
                    extra={
                        "source_event_id": detection.source_event_id,
                        "camera": detection.camera,
                        "reason": "queue_unavailable",
                    },
                )
                return

            try:
                event_queue.put_nowait(detection)
            except queue.Full:
                _mqtt_queue_rejections += 1
                logger.error(
                    "Frigate event queue is full; event rejected",
                    extra={
                        "source_event_id": detection.source_event_id,
                        "camera": detection.camera,
                        "reason": "queue_full",
                    },
                )
            else:
                logger.debug(
                    "Queued Frigate event",
                    extra={
                        "source_event_id": detection.source_event_id,
                        "camera": detection.camera,
                        "queue_depth": event_queue.qsize(),
                        "stage": "queued",
                    },
                )

        async def process_detection_queue() -> None:
            """Process queued events one at a time."""
            event_queue = _mqtt_event_queue
            if event_queue is None:
                return

            while True:
                try:
                    detection = await asyncio.to_thread(
                        event_queue.get,
                        True,
                        1.0,
                    )
                except queue.Empty:
                    continue

                try:
                    await on_detection_async(detection)
                finally:
                    event_queue.task_done()

        detection_worker_task = asyncio.create_task(process_detection_queue())

        inbox_service = MQTTInboxService(
            session_factory=session_factory,
            settings=settings,
        )
        _mqtt_inbox_service = inbox_service

        def processor_builder(session: AsyncSession) -> EventProcessor:
            return EventProcessor(
                session=session,
                camera_repository=CameraRepository(session),
                event_repository=EventRepository(session),
                security_engine=security_engine,
                security_engine_failure_mode=settings.security_engine_failure_mode,
                publisher=event_publisher,
                event_cooldown_seconds=settings.frigate_event_cooldown_seconds,
                person_tracker=person_tracker,
                security_engine_supports_tracking=(
                    using_local_security_engine
                    or settings.security_engine_supports_tracking
                ),
                alert_routing_destinations=settings.parsed_alert_routing_destinations,
                property_alert_destinations=settings.property_alert_destinations,
                weapon_detection_enabled=settings.weapon_detection_enabled,
                weapon_detection_labels=settings.parsed_weapon_detection_labels,
                weapon_detection_min_confidence=settings.weapon_detection_min_confidence,
                auto_dispatch_perimeter_incidents=settings.auto_dispatch_perimeter_incidents,
            )

        inbox_service.set_processor_builder(processor_builder)
        inbox_service.start_worker()

        _frigate_listener = FrigateListener(
            on_detection=on_detection,
            settings=settings,
            inbox_persister=inbox_service.ingest_message,
            loop=asyncio.get_running_loop(),
        )
        _mqtt_connected = _frigate_listener.start()

        if _mqtt_connected:
            logger.info(
                "Frigate MQTT listener started",
                extra={"host": settings.mqtt_host, "port": settings.mqtt_port},
            )
        else:
            logger.warning("Frigate MQTT listener failed to connect")

        async def expire_lost_tracks() -> None:
            while True:
                await asyncio.sleep(1)
                expired = person_tracker.expire_stale()
                for camera_id in {track.camera_id for track in expired}:
                    await event_publisher.publish_tracks(
                        camera_id,
                        person_tracker.tracks_for_camera(camera_id),
                    )

        track_reaper_task = asyncio.create_task(expire_lost_tracks())

    except Exception as error:
        logger.error(
            "Failed to initialize MQTT listener",
            extra={"error": str(error)},
            exc_info=True,
        )

    if session_factory is not None:

        async def run_dispatch_workers() -> None:
            timeout_worker = TimeoutEscalator(session_factory)
            sla_monitor = ResponseSLAMonitor(session_factory)
            next_location_cleanup = datetime.now(timezone.utc)
            # Preserve delivery intents by default. Recording a drill is opt-in
            # and must never silently mark a real notification as delivered.
            fake_provider = RecordingFakeProvider() if settings.dispatch_notification_provider == "recording-fake" else None
            app.state.notification_provider = fake_provider
            notification_worker = NotificationDispatcher(session_factory, fake_provider,
                worker_id="local-fake-provider") if fake_provider is not None else None
            external_worker = None
            if settings.dispatch_notification_provider in {'expo', 'routing'}:
                notification_worker = ExpoPushWorker(session_factory, settings.expo_push_access_token)
            if settings.dispatch_notification_provider == "routing":
                routing_provider = AlertRoutingProvider(
                    TwilioAlertProvider(TwilioConfig(
                        settings.twilio_account_sid,
                        settings.twilio_auth_token,
                        settings.twilio_sms_from,
                        settings.twilio_voice_from,
                        settings.twilio_whatsapp_from,
                    )) if settings.twilio_account_sid else None,
                    EmergencyWebhookProvider({
                        "police": settings.emergency_police_webhook_url,
                        "fire": settings.emergency_fire_webhook_url,
                        "ambulance": settings.emergency_ambulance_webhook_url,
                    }, settings.emergency_webhook_secret) if any((
                        settings.emergency_police_webhook_url,
                        settings.emergency_fire_webhook_url,
                        settings.emergency_ambulance_webhook_url,
                    )) else None,
                    email=SmtpAlertProvider(
                        settings.alert_smtp_host, settings.alert_smtp_port, settings.alert_smtp_from,
                        settings.alert_smtp_username, settings.alert_smtp_password,
                    ) if settings.alert_smtp_host else None,
                )
                external_worker = ExternalAlertDispatcher(session_factory, routing_provider)

            while True:
                try:
                    await timeout_worker.run_once()
                    await sla_monitor.run_once()
                    if notification_worker is not None:
                        await notification_worker.run_once()
                    if external_worker is not None:
                        await external_worker.run_once()
                    now = datetime.now(timezone.utc)
                    if now >= next_location_cleanup:
                        async with session_factory() as session, session.begin():
                            await session.execute(delete(MarshalLocationHistory).where(
                                MarshalLocationHistory.recorded_at < now - timedelta(hours=24)))
                        next_location_cleanup = now + timedelta(hours=1)
                except Exception:
                    logger.exception("Dispatch worker iteration failed")

                await asyncio.sleep(2)

        dispatch_worker_task = asyncio.create_task(run_dispatch_workers())

    yield

    if _frigate_listener is not None:
        _frigate_listener.stop()
        logger.info("Frigate MQTT listener stopped")

    if _mqtt_inbox_service is not None:
        await _mqtt_inbox_service.stop_worker()

    if track_reaper_task is not None:
        track_reaper_task.cancel()
        try:
            await track_reaper_task
        except asyncio.CancelledError:
            pass

    # Give queued detections a chance to finish before stopping the worker.
    if detection_worker_task is not None:
        event_queue = _mqtt_event_queue
        if event_queue is not None:
            try:
                await asyncio.wait_for(
                    asyncio.to_thread(event_queue.join),
                    timeout=10,
                )
            except asyncio.TimeoutError:
                logger.error(
                    "Timed out draining Frigate events at shutdown",
                    extra={"queue_depth": event_queue.qsize()},
                )

        detection_worker_task.cancel()
        try:
            await detection_worker_task
        except asyncio.CancelledError:
            pass

    if dispatch_worker_task is not None:
        dispatch_worker_task.cancel()
        try:
            await dispatch_worker_task
        except asyncio.CancelledError:
            pass

    _mqtt_event_queue = None
    _mqtt_connected = False

    await dispose_database()
    logger.info("Application shutdown")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""

    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Edge-oriented security surveillance backend.",
        lifespan=lifespan,
    )
    app.add_middleware(EvidenceUploadLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.parsed_cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(sos_router, prefix="/api/v1")
    app.include_router(health_router)
    app.include_router(cameras_router, prefix="/api/v1")
    app.include_router(perimeter_router, prefix="/api/v1")
    app.include_router(perimeter_dashboard_router, prefix="/api/v1")
    app.include_router(events_router, prefix="/api/v1")
    app.include_router(frigate_router, prefix="/api/v1")
    app.include_router(realtime_router, prefix="/api/v1")
    app.include_router(tracks_router, prefix="/api/v1")
    app.include_router(incidents_router, prefix="/api/v1")
    app.include_router(properties_router, prefix="/api/v1")
    app.include_router(evidence_router, prefix="/api/v1")
    app.include_router(reporter_router, prefix="/api/v1")
    app.include_router(reporter_live_router, prefix="/api/v1")
    app.include_router(account_recovery_router, prefix="/api/v1")
    app.include_router(dispatch_router, prefix="/api/v1")
    app.include_router(marshal_router, prefix="/api/v1")
    app.include_router(marshal_onboarding_router, prefix="/api/v1")
    app.include_router(dashboard_router, prefix="/api/v1")
    app.include_router(operator_cases_router, prefix="/api/v1")
    register_exception_handlers(app)
    return app


app = create_app()