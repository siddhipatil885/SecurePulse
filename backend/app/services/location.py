"""Privacy-preserving, provider-independent location calculations."""

from math import asin, cos, radians, sin, sqrt, isfinite
from datetime import datetime, timezone
import httpx
from app.core.config import get_settings

EARTH_RADIUS_M = 6_371_000
DEFAULT_URBAN_SPEED_MPS = 8.0
MIN_MOVING_SPEED_MPS = 1.0


def distance_metres(
    latitude: float, longitude: float, target_latitude: float, target_longitude: float
) -> float:
    """Return a great-circle distance for short-range ETA estimates."""
    lat1, lat2 = radians(latitude), radians(target_latitude)
    delta_lat = lat2 - lat1
    delta_lon = radians(target_longitude - longitude)
    value = sin(delta_lat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lon / 2) ** 2
    return 2 * EARTH_RADIUS_M * asin(sqrt(min(1.0, value)))


def estimate_eta_seconds(distance_m: float, speed_mps: float | None) -> int:
    """Estimate arrival using current speed or a conservative urban fallback."""
    speed = speed_mps if speed_mps is not None and speed_mps >= MIN_MOVING_SPEED_MPS else DEFAULT_URBAN_SPEED_MPS
    return max(0, round(distance_m / speed))


MAX_ETA_LOCATION_ACCURACY_M = 100.0


async def arrival_estimate(latitude, longitude, target_latitude, target_longitude, speed_mps, updated_at, accuracy_m=None):
    """Route duration/distance, or an explicitly identified straight-line fallback."""
    updated_at = updated_at.replace(tzinfo=timezone.utc) if updated_at.tzinfo is None else updated_at
    age = (datetime.now(timezone.utc) - updated_at).total_seconds()
    if age < -5 or age > 30:
        return {}
    # A poor fix can place the responder on the wrong road or even beyond the
    # destination. Keep displaying the reported point, but avoid false precision.
    if accuracy_m is not None and accuracy_m > MAX_ETA_LOCATION_ACCURACY_M:
        return {}
    settings = get_settings()
    if settings.routing_base_url:
        try:
            async with httpx.AsyncClient(timeout=settings.routing_timeout_seconds) as client:
                response = await client.get(settings.routing_base_url.rstrip("/") +
                    f"/route/v1/driving/{longitude},{latitude};{target_longitude},{target_latitude}",
                    params={"overview": "simplified", "geometries": "geojson", "alternatives": "false", "steps": "false"})
                response.raise_for_status()
                payload = response.json()
                route = payload["routes"][0]
                duration, distance = float(route["duration"]), float(route["distance"])
                if payload.get("code") == "Ok" and all(isfinite(v) and v >= 0 for v in (duration, distance)):
                    result = {"distance_m": round(distance, 1), "eta_seconds": round(duration), "eta_source": "road_route"}
                    geometry = route.get("geometry")
                    coordinates = geometry.get("coordinates", []) if isinstance(geometry, dict) else []
                    if isinstance(coordinates, list) and 2 <= len(coordinates) <= 500:
                        points = []
                        for pair in coordinates:
                            if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                                points = []
                                break
                            lon, lat = float(pair[0]), float(pair[1])
                            if not (isfinite(lat) and isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
                                points = []
                                break
                            points.append({"latitude": lat, "longitude": lon})
                        if len(points) >= 2:
                            result["route_coordinates"] = points
                    return result
        except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError):
            pass
    distance = distance_metres(latitude, longitude, target_latitude, target_longitude)
    return {"distance_m": round(distance, 1), "eta_seconds": estimate_eta_seconds(distance, speed_mps),
        "eta_source": "gps_speed" if speed_mps is not None and speed_mps >= MIN_MOVING_SPEED_MPS else "urban_fallback"}
