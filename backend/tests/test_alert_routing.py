import hashlib
import hmac
import json

import httpx
import pytest

from app.services.alert_routing import (
    AlertRoutingProvider,
    EmergencyWebhookProvider,
    SmtpAlertProvider,
    TwilioAlertProvider,
    TwilioConfig,
)


@pytest.mark.asyncio
async def test_email_alert_uses_configured_transport_without_incident_details(monkeypatch):
    sent = []
    monkeypatch.setattr(SmtpAlertProvider, "_send", lambda _provider, message: sent.append(message))
    smtp = SmtpAlertProvider("smtp.example.test", 465, "alerts@example.test")
    provider = AlertRoutingProvider(None, None, email=smtp)
    for _ in range(2):
        result = await provider.deliver("email:owner@example.test", "INCIDENT_EXTERNAL_ALERT",
                                        {"reason": "Tenant-private detail"}, "email-test")
        assert result.delivered
    assert sent[0]["To"] == "owner@example.test"
    assert sent[0]["Message-ID"] == sent[1]["Message-ID"]
    assert "Tenant-private detail" not in sent[0].get_content()
    invalid = await provider.deliver("email:not-an-address", "INCIDENT_EXTERNAL_ALERT", {}, "invalid")
    assert not invalid.delivered and len(sent) == 2


@pytest.mark.asyncio
async def test_twilio_routes_sms_voice_and_whatsapp_without_leaking_credentials():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(201, json={"sid": "SM123"})

    provider = TwilioAlertProvider(
        TwilioConfig("AC123", "secret", "+15550001", "+15550002", "+15550003"),
        transport=httpx.MockTransport(handler),
    )
    for destination in ("sms:+15550010", "voice:+15550010", "whatsapp:+15550010"):
        result = await provider.deliver(destination, "INCIDENT_OPENED", {"severity": "HIGH", "incident_id": 7}, "key-7")
        assert result.delivered
    assert len(calls) == 3
    assert calls[0].url.path.endswith("/Messages.json")
    assert calls[1].url.path.endswith("/Calls.json")
    assert "secret" not in str(calls[0].content)


@pytest.mark.asyncio
async def test_emergency_webhook_is_signed_and_idempotent():
    calls = []
    secret = "webhook-secret"

    def handler(request):
        calls.append(request)
        expected = hmac.new(secret.encode(), request.content, hashlib.sha256).hexdigest()
        assert request.headers["X-SecurePulse-Signature"] == expected
        assert json.loads(request.content)["idempotency_key"] == "incident-7"
        return httpx.Response(202, headers={"x-request-id": "agency-1"})

    provider = EmergencyWebhookProvider(
        {"police": "https://agency.example/alerts"}, secret, httpx.MockTransport(handler)
    )
    result = await provider.deliver("emergency:police", "INCIDENT_OPENED", {"incident_id": 7}, "incident-7")
    assert result.delivered and result.provider_message_id == "agency-1"
    assert len(calls) == 1
