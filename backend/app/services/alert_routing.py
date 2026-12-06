"""Explicit external alert adapters.

Destinations are intentionally explicit (``sms:+...``, ``voice:+...``,
``whatsapp:+...`` and ``emergency:police|fire|ambulance``). No provider is
contacted unless routing is enabled and its credentials or endpoint is set.
"""

import asyncio
from dataclasses import dataclass
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
import hashlib
import hmac
import json
import smtplib
import ssl
from typing import Any

import httpx

from app.services.dispatch_workers import DeliveryResult


@dataclass(frozen=True)
class TwilioConfig:
    account_sid: str
    auth_token: str
    sms_from: str = ""
    voice_from: str = ""
    whatsapp_from: str = ""


class TwilioAlertProvider:
    name = "twilio"

    def __init__(self, config: TwilioConfig, transport: httpx.AsyncBaseTransport | None = None):
        self.config = config
        self.transport = transport

    async def deliver(self, destination: str, event_type: str, payload: dict[str, Any],
                      idempotency_key: str) -> DeliveryResult:
        channel, recipient = destination.split(":", 1) if ":" in destination else ("", "")
        sender = {
            "sms": self.config.sms_from,
            "voice": self.config.voice_from,
            "whatsapp": self.config.whatsapp_from,
        }.get(channel, "")
        if channel not in {"sms", "voice", "whatsapp"} or not recipient or not sender:
            return DeliveryResult(False, error="invalid_or_unconfigured_twilio_destination")
        body = self._message(event_type, payload)
        data = {"To": self._address(channel, recipient), "From": self._address(channel, sender)}
        if channel == "voice":
            data["Twiml"] = f"<Response><Say>{body}</Say></Response>"
        else:
            data["Body"] = body
        url = f"https://api.twilio.com/2010-04-01/Accounts/{self.config.account_sid}/Messages.json" if channel != "voice" else (
            f"https://api.twilio.com/2010-04-01/Accounts/{self.config.account_sid}/Calls.json"
        )
        auth = (self.config.account_sid, self.config.auth_token)
        async with httpx.AsyncClient(timeout=15, transport=self.transport) as client:
            response = await client.post(url, data=data, auth=auth)
        if response.status_code >= 400:
            return DeliveryResult(False, error=f"twilio_http_{response.status_code}")
        result = response.json()
        return DeliveryResult(True, provider_message_id=result.get("sid"), metadata={"channel": channel})

    @staticmethod
    def _address(channel: str, value: str) -> str:
        return value if channel != "whatsapp" or value.startswith("whatsapp:") else f"whatsapp:{value}"

    @staticmethod
    def _message(event_type: str, payload: dict[str, Any]) -> str:
        severity = str(payload.get("severity", "unknown")).upper()
        incident_id = payload.get("incident_id") or payload.get("security_event_id", "unknown")
        priority = str(payload.get("priority", "Review"))
        action = str(payload.get("recommended_action", "Review the incident in SecurePulse."))
        return f"SecurePulse {severity} alert. Incident {incident_id}. Priority {priority}. {action} Event: {event_type}."


class EmergencyWebhookProvider:
    name = "emergency-webhook"

    def __init__(self, endpoints: dict[str, str], secret: str = "",
                 transport: httpx.AsyncBaseTransport | None = None):
        self.endpoints = endpoints
        self.secret = secret.encode()
        self.transport = transport

    async def deliver(self, destination: str, event_type: str, payload: dict[str, Any],
                      idempotency_key: str) -> DeliveryResult:
        agency = destination.removeprefix("emergency:")
        url = self.endpoints.get(agency, "")
        if not url:
            return DeliveryResult(False, error=f"unconfigured_emergency_{agency}")
        body = {"event_type": event_type, "idempotency_key": idempotency_key, "incident": payload}
        encoded = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
        headers = {"Content-Type": "application/json", "Idempotency-Key": idempotency_key}
        if self.secret:
            headers["X-SecurePulse-Signature"] = hmac.new(self.secret, encoded, hashlib.sha256).hexdigest()
        async with httpx.AsyncClient(timeout=15, transport=self.transport) as client:
            response = await client.post(url, content=encoded, headers=headers)
        if response.status_code >= 400:
            return DeliveryResult(False, error=f"emergency_webhook_http_{response.status_code}")
        return DeliveryResult(True, provider_message_id=response.headers.get("x-request-id"),
                             metadata={"agency": agency})


@dataclass(frozen=True, repr=False)
class SmtpAlertProvider:
    host: str
    port: int
    sender: str
    username: str = ""
    password: str = ""

    async def deliver(self, destination: str, event_type: str, payload: dict[str, Any],
                      idempotency_key: str) -> DeliveryResult:
        try:
            recipient = Address(addr_spec=destination.removeprefix("email:"))
            sender = Address(addr_spec=self.sender)
            if not recipient.domain or not sender.domain:
                raise ValueError("Email address is incomplete.")
            message = EmailMessage()
            message["From"] = sender
            message["To"] = recipient
            message["Subject"] = "SecurePulse camera incident"
            message_id = hashlib.sha256(idempotency_key.encode()).hexdigest()
            message["Message-ID"] = f"<securepulse-{message_id}@{sender.domain}>"
            message.set_content("A camera incident requires review. Open the SecurePulse dashboard to view it.")
        except (ValueError, HeaderParseError):
            return DeliveryResult(False, error="invalid_email_destination")
        try:
            await asyncio.to_thread(self._send, message)
        except (OSError, smtplib.SMTPException):
            return DeliveryResult(False, error="smtp_delivery_failed")
        return DeliveryResult(True, provider_message_id=str(message["Message-ID"]), metadata={"channel": "email"})

    def _send(self, message: EmailMessage) -> None:
        with smtplib.SMTP_SSL(self.host, self.port, timeout=10, context=ssl.create_default_context()) as connection:
            if self.username:
                connection.login(self.username, self.password)
            connection.send_message(message)


class AlertRoutingProvider:
    """Route explicit destinations to configured external providers."""

    name = "external-alert-routing"

    def __init__(self, twilio: TwilioAlertProvider | None,
                 emergency: EmergencyWebhookProvider | None, email: SmtpAlertProvider | None = None):
        self.twilio = twilio
        self.emergency = emergency
        self.email = email

    async def deliver(self, destination: str, event_type: str, payload: dict[str, Any],
                      idempotency_key: str) -> DeliveryResult:
        if destination.startswith("email:"):
            if not self.email:
                return DeliveryResult(False, error="smtp_not_configured")
            return await self.email.deliver(destination, event_type, payload, idempotency_key)
        if destination.startswith(("sms:", "voice:", "whatsapp:")):
            if not self.twilio:
                return DeliveryResult(False, error="twilio_not_configured")
            return await self.twilio.deliver(destination, event_type, payload, idempotency_key)
        if destination.startswith("emergency:"):
            if not self.emergency:
                return DeliveryResult(False, error="emergency_webhook_not_configured")
            return await self.emergency.deliver(destination, event_type, payload, idempotency_key)
        return DeliveryResult(False, error="unsupported_external_destination")
