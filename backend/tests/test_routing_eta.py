from datetime import datetime, timedelta, timezone
import httpx
import pytest
from app.core.config import Settings
from app.services import location

@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["road", "timeout", "no_route", "invalid"])
async def test_routing_and_fallback(monkeypatch, mode):
    settings = Settings(_env_file=None, routing_base_url="https://router.example")
    monkeypatch.setattr(location, "get_settings", lambda: settings)
    calls = []
    class Client:
        def __init__(self, **kwargs): assert kwargs["timeout"] == 2
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, url, params):
            calls.append(url)
            if mode == "timeout": raise httpx.ReadTimeout("fixture")
            payload = {"code": "Ok", "routes": [{"duration": 180, "distance": 2100,
                "geometry": {"coordinates": [[73, 18], [73.01, 18.01]]}}]}
            if mode == "no_route": payload = {"code": "NoRoute", "routes": []}
            if mode == "invalid": payload["routes"][0]["duration"] = float("nan")
            return httpx.Response(200, json=payload, request=httpx.Request("GET", url)) if mode != "invalid" else type("Result", (), {"raise_for_status": lambda self: None, "json": lambda self: payload})()
    monkeypatch.setattr(location.httpx, "AsyncClient", Client)
    result = await location.arrival_estimate(18, 73, 18.01, 73.01, 0, datetime.now(timezone.utc))
    assert "/73,18;73.01,18.01" in calls[0]
    if mode == "road":
        assert result == {"distance_m": 2100, "eta_seconds": 180, "eta_source": "road_route",
            "route_coordinates": [{"latitude": 18, "longitude": 73}, {"latitude": 18.01, "longitude": 73.01}]}
    else: assert result["eta_source"] == "urban_fallback"

@pytest.mark.asyncio
@pytest.mark.parametrize("seconds", [31, -10])
async def test_stale_and_future_fix_has_no_eta(monkeypatch, seconds):
    def no_network(*args, **kwargs): raise AssertionError("Stale fixes must not use routing")
    monkeypatch.setattr(location.httpx, "AsyncClient", no_network)
    assert await location.arrival_estimate(18, 73, 19, 74, 10, datetime.now(timezone.utc) - timedelta(seconds=seconds)) == {}

@pytest.mark.asyncio
async def test_poor_accuracy_fix_has_no_eta(monkeypatch):
    def no_network(*args, **kwargs): raise AssertionError("Poor-accuracy fixes must not use routing")
    monkeypatch.setattr(location.httpx, "AsyncClient", no_network)
    assert await location.arrival_estimate(18, 73, 19, 74, 10, datetime.now(timezone.utc), 101) == {}
