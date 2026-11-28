import type {
  Camera,
  PersonTrack,
  SecurityAlert,
  SecurityEvent,
} from "./types";

interface ApiCamera {
  id: number;
  name: string;
  frigate_camera_name: string;
  location: string | null;
  enabled: boolean;
  created_at: string | null;
  updated_at: string | null;
}

interface ApiEvent {
  id: number;
  camera_id: number;
  event_type: string;
  object_type: string;
  confidence: number;
  timestamp: string;
  severity: string;
  status: string;
  reason: string | null;
  metadata: Record<string, unknown>;
  property_id: number;
}

export interface EventPage {
  items: ApiEvent[];
  page: number;
  page_size: number;
  total: number;
}

interface ApiTrack {
  track_id: string;
  camera_id: string;
  object_type: "person";
  first_seen: string;
  last_seen: string;
  bounding_box: PersonTrack["boundingBox"];
  confidence: number;
  frame_width: number;
  frame_height: number;
  state: PersonTrack["state"];
  face_visible: boolean | null;
}

export interface DashboardData {
  cameras: Camera[];
  events: SecurityEvent[];
  alerts: SecurityAlert[];
  tracksByCamera: Record<string, PersonTrack[]>;
  activeAlertCount: number;
  criticalAlertCount: number;
}

export function mapTrack(track: ApiTrack): PersonTrack {
  return {
    trackId: track.track_id,
    cameraId: String(track.camera_id),
    objectType: track.object_type,
    firstSeen: track.first_seen,
    lastSeen: track.last_seen,
    boundingBox: track.bounding_box,
    confidence: track.confidence,
    frameWidth: track.frame_width,
    frameHeight: track.frame_height,
    state: track.state,
    faceVisible: track.face_visible,
  };
}

export const apiBaseUrl = (
  import.meta.env.VITE_API_BASE_URL ?? "/api/v1"
).replace(/\/$/, "");
let accessToken = "";

export function setAccessToken(token: string) {
  accessToken = token.trim();
}
export function authorizationHeaders(): Record<string, string> {
  return accessToken ? { Authorization: `Bearer ${accessToken}` } : {};
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function apiFetch(
  path: string,
  init: RequestInit = {},
): Promise<Response> {
  const headers = new Headers(init.headers);
  Object.entries(authorizationHeaders()).forEach(([key, value]) =>
    headers.set(key, value),
  );
  const response = await fetch(`${apiBaseUrl}${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      body?.error?.message ??
        body?.detail ??
        `Request failed (${response.status})`,
    );
  }
  return response;
}

export async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await apiFetch(path, { signal });
  return response.json() as Promise<T>;
}

export async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await apiFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return response.json() as Promise<T>;
}

export function eventStreamUrl(): string {
  const url = new URL(
    import.meta.env.VITE_WS_URL ?? `${apiBaseUrl}/events/stream`,
    window.location.href,
  );
  url.protocol =
    url.protocol === "https:" || url.protocol === "wss:" ? "wss:" : "ws:";
  return url.toString();
}

export function eventStreamProtocols(): string[] {
  return accessToken ? ["bearer", accessToken] : [];
}

export const isActiveIncident = (event: SecurityEvent) =>
  !["RESOLVED", "DISMISSED", "CLOSED"].includes(
    event.status?.toUpperCase() ?? "",
  );

function mapCamera(camera: ApiCamera): Camera {
  return {
    id: String(camera.id),
    name: camera.name,
    frigateCameraName: camera.frigate_camera_name,
    status: camera.enabled ? "enabled" : "disabled",
    lastSeen: camera.updated_at ?? camera.created_at ?? "",
  };
}

export function mapEvent(event: ApiEvent): SecurityEvent {
  return {
    id: String(event.id),
    cameraId: String(event.camera_id),
    type: event.event_type,
    objectType: event.object_type,
    timestamp: event.timestamp,
    confidence: event.confidence,
    severity: event.severity,
    status: event.status,
    metadata: event.metadata,
    propertyId: event.property_id,
    reason: event.reason,
  };
}

export function mapAlert(event: SecurityEvent): SecurityAlert {
  const severity = event.severity?.toLowerCase();
  const status = event.status?.toLowerCase();
  return {
    id: event.id,
    cameraId: event.cameraId,
    severity:
      severity === "critical"
        ? "critical"
        : severity === "high"
          ? "warning"
          : "info",
    type: event.type,
    timestamp: event.timestamp,
    status:
      status === "resolved"
        ? "resolved"
        : status === "acknowledged"
          ? "acknowledged"
          : "active",
  };
}

export async function fetchDashboardData(
  signal?: AbortSignal,
): Promise<DashboardData> {
  const [apiCameras, eventPage, apiTracks, alertPage, criticalPage] =
    await Promise.all([
      get<ApiCamera[]>("/cameras?page_size=100", signal),
      get<EventPage>("/events?page=1&page_size=100", signal),
      get<Record<string, ApiTrack[]>>("/tracks", signal),
      get<EventPage>("/events?active_alerts=true&page_size=100", signal),
      get<EventPage>(
        "/events?active_alerts=true&severity=CRITICAL&page_size=1",
        signal,
      ),
    ]);
  const events = eventPage.items.map(mapEvent);
  const alerts = alertPage.items
    .map(mapEvent)
    .filter(isActiveIncident)
    .filter((event) =>
      ["high", "critical"].includes(event.severity?.toLowerCase() ?? ""),
    )
    .map(mapAlert);

  return {
    cameras: apiCameras.map(mapCamera),
    events,
    alerts,
    activeAlertCount: alertPage.total,
    criticalAlertCount: criticalPage.total,
    tracksByCamera: Object.fromEntries(
      Object.entries(apiTracks).map(([cameraId, tracks]) => [
        cameraId,
        tracks.map(mapTrack),
      ]),
    ),
  };
}

export function frigateWebRtcUrl(cameraId: string): string {
  return `${apiBaseUrl}/frigate/cameras/${encodeURIComponent(cameraId)}/webrtc`;
}
