import type { Camera, PersonTrack, SecurityAlert, SecurityEvent } from './types';
import type { CaseOverview } from './cases';

interface ApiCamera {
  id: number;
  name: string;
  frigate_camera_name: string;
  location: string | null;
  enabled: boolean;
  created_at: string | null;
  updated_at: string | null;
  health_status?: string | null;
  health_observed_at?: string | null;
}

interface ApiEvent {
  id: number;
  property_id: number;
  camera_id: number;
  event_type: string;
  object_type: string;
  confidence: number;
  timestamp: string;
  severity: string;
  status: string;
  reason: string | null;
  metadata: Record<string, unknown>;
}

interface EventPage {
  items: ApiEvent[];
}

interface ApiTrack {
  track_id: string;
  camera_id: string;
  object_type: 'person';
  first_seen: string;
  last_seen: string;
  bounding_box: PersonTrack['boundingBox'];
  confidence: number;
  frame_width: number;
  frame_height: number;
  state: PersonTrack['state'];
  face_visible: boolean | null;
}

export interface DashboardData {
  cameras: Camera[];
  events: SecurityEvent[];
  alerts: SecurityAlert[];
  tracksByCamera: Record<string, PersonTrack[]>;
  overview: { total_incidents: number; active_incidents: number; critical_incidents: number };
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

const apiBaseUrl = (import.meta.env?.VITE_API_BASE_URL ?? '/api/v1').replace(/\/$/, '');

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) { super(message); this.status = status; }
}

export const dashboardBase = `${apiBaseUrl}/dashboard`;
let sessionVersion = 0;
export function resetSessionRequests() { sessionVersion += 1; }

async function dashboardResponse(path: string, options: RequestInit): Promise<Response> {
  const version = sessionVersion;
  const response = await fetch(`${dashboardBase}${path}`, {
    ...options, credentials: 'include',
    headers: { 'X-Dashboard-Request': '1', ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...options.headers },
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const message = data.error?.message ?? (Array.isArray(data.detail)
      ? data.detail.map((item: { msg: string }) => item.msg).join('. ') : 'Unable to complete this request. Please try again.');
    if (!options.signal?.aborted && version === sessionVersion && path.startsWith('/properties')) {
      if (response.status === 401) window.dispatchEvent(new Event('dashboard-session-expired'));
      if (response.status === 403) window.dispatchEvent(new Event('dashboard-access-changed'));
    }
    throw new ApiError(message, response.status);
  }
  return response;
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await dashboardResponse(path, options);
  return response.status === 204 ? undefined as T : response.json() as Promise<T>;
}

export async function download(path: string, options: RequestInit = {}): Promise<Blob> {
  return (await dashboardResponse(path, options)).blob();
}

function mapCamera(camera: ApiCamera & {
  health_details?: {
    connection_state: string;
    stream_available: boolean;
    camera_fps: number | null;
    process_fps: number | null;
    detection_fps: number | null;
    detection_enabled: boolean | null;
    last_successful_frame_at: string | null;
    reconnection_attempts: number;
    last_detection_at: string | null;
    decoding_errors: number;
  } | null;
}): Camera {
  return {
    id: String(camera.id),
    name: camera.name,
    frigateCameraName: camera.frigate_camera_name,
    status: camera.enabled ? 'enabled' : 'disabled',
    lastSeen: camera.updated_at ?? camera.created_at ?? '',
    healthStatus: camera.health_status ?? 'unknown',
    healthDetails: camera.health_details
      ? {
          connectionState: camera.health_details.connection_state,
          streamAvailable: camera.health_details.stream_available,
          cameraFps: camera.health_details.camera_fps,
          processFps: camera.health_details.process_fps,
          detectionFps: camera.health_details.detection_fps,
          detectionEnabled: camera.health_details.detection_enabled,
          lastSuccessfulFrameAt: camera.health_details.last_successful_frame_at,
          reconnectionAttempts: camera.health_details.reconnection_attempts,
          lastDetectionAt: camera.health_details.last_detection_at,
          decodingErrors: camera.health_details.decoding_errors,
        }
      : undefined,
  };
}

export function mapEvent(event: ApiEvent): SecurityEvent {
  return {
    id: String(event.id),
    propertyId: event.property_id,
    cameraId: String(event.camera_id),
    type: event.event_type,
    objectType: event.object_type,
    timestamp: event.timestamp,
    confidence: event.confidence,
    severity: event.severity,
    status: event.status,
    metadata: event.metadata,
  };
}

export function mapAlert(event: SecurityEvent): SecurityAlert {
  const severity = event.severity?.toLowerCase();
  const status = event.status?.toLowerCase();
  return {
    id: event.id,
    cameraId: event.cameraId,
    severity: severity === 'critical' ? 'critical' : severity === 'high' ? 'warning' : 'info',
    type: event.type,
    timestamp: event.timestamp,
    status: ['resolved', 'dismissed', 'closed'].includes(status ?? '') ? 'resolved' : status === 'acknowledged' ? 'acknowledged' : 'active',
  };
}

export async function fetchDashboardData(propertyId: number, signal?: AbortSignal, unified = false): Promise<DashboardData> {
  const base = `/properties/${propertyId}`;
  const [apiCameras, eventPage, apiTracks, cameraOverview, caseOverview, alertPage] = await Promise.all([
    request<ApiCamera[]>(`${base}/cameras`, { signal }),
    request<EventPage>(`${base}/incidents`, { signal }),
    request<Record<string, ApiTrack[]>>(`${base}/tracks`, { signal }),
    request<DashboardData['overview']>(`${base}/overview`, { signal }),
    unified ? request<CaseOverview>(`${base}/cases/overview`, { signal }) : Promise.resolve(null),
    request<EventPage>(`${base}/incidents?active_alerts=true`, { signal }),
  ]);
  const events = eventPage.items.map(mapEvent);
  const alerts = alertPage.items.map(mapEvent)
    .filter((event) => ['high', 'critical'].includes(event.severity?.toLowerCase() ?? ''))
    .map(mapAlert);

  return {
    overview: caseOverview ? { total_incidents: caseOverview.total, active_incidents: caseOverview.active,
      critical_incidents: cameraOverview.critical_incidents } : cameraOverview,
    cameras: apiCameras.map(mapCamera),
    events,
    alerts,
    tracksByCamera: Object.fromEntries(
      Object.entries(apiTracks).map(([cameraId, tracks]) => [cameraId, tracks.map(mapTrack)]),
    ),
  };
}

export function frigateWebRtcUrl(propertyId: number, cameraId: string): string {
  return `${dashboardBase}/properties/${propertyId}/cameras/${encodeURIComponent(cameraId)}/webrtc`;
}

export interface DiscoveredStreamProfile {
  token: string;
  name: string;
  rtsp_url: string | null;
  encoding: string | null;
  resolution: string | null;
}

export interface DiscoveredCamera {
  ip_address: string;
  port: number;
  manufacturer: string | null;
  model: string | null;
  protocol: 'onvif' | 'manual_rtsp';
  onvif_xaddr: string | null;
  profiles: DiscoveredStreamProfile[];
}

export interface CameraValidationResult {
  reachable: boolean;
  authenticated: boolean;
  frame_captured: boolean;
  sanitized_rtsp_url: string;
  codec: string | null;
  resolution: string | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  preview_jpeg_base64: string | null;
  error_code: string | null;
  message: string;
}

export interface CameraRegisterPayload {
  property_id: number;
  name: string;
  location: string | null;
  rtsp_url: string;
  username?: string;
  password?: string;
  stream_profile?: string;
  discovery_protocol: 'onvif' | 'manual_rtsp';
  enabled: boolean;
  detect_width?: number;
  detect_height?: number;
  detect_fps?: number;
}

export async function fetchWebRtcIceServers(propertyId: number, signal?: AbortSignal): Promise<RTCIceServer[]> {
  try {
    const result = await request<{ ice_servers: RTCIceServer[] }>(`/properties/${propertyId}/cameras/webrtc-config`, { signal });
    return Array.isArray(result.ice_servers) ? result.ice_servers : [];
  } catch {
    return [];
  }
}

export function discoverPropertyCameras(propertyId: number, networkCidr: string): Promise<DiscoveredCamera[]> {
  return request<DiscoveredCamera[]>(`/properties/${propertyId}/cameras/discover`, {
    method: 'POST',
    body: JSON.stringify({ network_cidr: networkCidr, timeout_seconds: 2.0 }),
  });
}

export function validatePropertyCamera(
  propertyId: number,
  payload: { rtsp_url: string; username?: string; password?: string; capture_preview?: boolean },
): Promise<CameraValidationResult> {
  return request<CameraValidationResult>(`/properties/${propertyId}/cameras/validate`, {
    method: 'POST',
    body: JSON.stringify({ ...payload, capture_preview: payload.capture_preview ?? true }),
  });
}

export function registerPropertyCamera(propertyId: number, payload: CameraRegisterPayload): Promise<ApiCamera> {
  return request<ApiCamera>(`/properties/${propertyId}/cameras`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function setPropertyCameraEnabled(propertyId: number, cameraId: string, enabled: boolean): Promise<ApiCamera> {
  return request<ApiCamera>(`/properties/${propertyId}/cameras/${encodeURIComponent(cameraId)}`, {
    method: 'PATCH',
    body: JSON.stringify({ enabled }),
  });
}

export function reconnectPropertyCamera(propertyId: number, cameraId: string): Promise<{
  camera_id: number;
  frigate_camera_name: string;
  reconnected: boolean;
  connection_state: string;
  reconnection_attempts: number;
  message: string;
}> {
  return request(`/properties/${propertyId}/cameras/${encodeURIComponent(cameraId)}/reconnect`, {
    method: 'POST',
  });
}

export function deletePropertyCamera(propertyId: number, cameraId: string): Promise<{
  camera_id: number;
  frigate_camera_name: string;
  deleted: boolean;
  frigate_updated: boolean;
  message: string;
}> {
  return request(`/properties/${propertyId}/cameras/${encodeURIComponent(cameraId)}`, {
    method: 'DELETE',
  });
}

export interface PropertyAccess { id: number; name: string; address: string | null; latitude?: number | null; longitude?: number | null; role: 'owner' | 'dispatcher' | 'reporter' }
export interface Profile { id: number; name: string; email: string; preferred_language?: 'en' | 'hi' | 'mr'; properties: PropertyAccess[] }
export interface IncidentHistory { id: number; previous_status: string | null; new_status: string; actor_subject: string; reason: string; occurred_at: string }
export interface Evidence { id: number; type: string; timestamp: string }
export interface IncidentRecord extends ApiEvent { zone: string | null }
export type IncidentAction = 'acknowledge' | 'resolve' | 'dismiss' | 'reopen';

export function allowedActions(status: string): IncidentAction[] {
  if (status === 'OPEN') return ['acknowledge', 'resolve', 'dismiss'];
  if (status === 'ACKNOWLEDGED') return ['resolve', 'dismiss'];
  if (status === 'UNCLASSIFIED') return ['dismiss'];
  if (['RESOLVED', 'DISMISSED', 'CLOSED'].includes(status)) return ['reopen'];
  return [];
}

export type MqttInboxStatus =
  | 'PENDING'
  | 'PROCESSING'
  | 'RETRY_SCHEDULED'
  | 'PROCESSED'
  | 'DUPLICATE'
  | 'DEAD_LETTER';

export interface MqttMetricsSnapshot {
  scope?: 'property' | 'global';
  messages_received?: number;
  messages_persisted?: number;
  messages_processed?: number;
  messages_duplicate?: number;
  messages_failed?: number;
  messages_dead_letter?: number;
  reconnect_count?: number;
  average_ingestion_latency_ms?: number;
  average_processing_latency_ms?: number;
}

export interface MqttMetricsResponse {
  status: string;
  metrics: MqttMetricsSnapshot;
  inbox_counts: Partial<Record<MqttInboxStatus, number>>;
}

export interface MqttInboxItem {
  id: number;
  source_system: string;
  source_event_id: string;
  event_phase: string;
  camera_name: string;
  object_type: string;
  confidence: number;
  topic: string;
  status: MqttInboxStatus;
  retry_count: number;
  max_retries: number;
  property_id: number | null;
  camera_id: number | null;
  security_event_id: number | null;
  error_reason: string | null;
  last_error: string | null;
  occurred_at: string | null;
  received_at: string | null;
  next_retry_at: string | null;
  processing_started_at: string | null;
  processed_at: string | null;
}

export interface MqttInboxPage {
  items: MqttInboxItem[];
  total: number;
  page: number;
  page_size: number;
}

export function fetchPropertyMqttMetrics(
  propertyId: number,
  signal?: AbortSignal,
): Promise<MqttMetricsResponse> {
  return request<MqttMetricsResponse>(`/properties/${propertyId}/mqtt/metrics`, { signal });
}

export function fetchPropertyMqttInbox(
  propertyId: number,
  params: {
    status?: MqttInboxStatus | '';
    camera_name?: string;
    page?: number;
    page_size?: number;
  },
  signal?: AbortSignal,
): Promise<MqttInboxPage> {
  const query = new URLSearchParams();
  if (params.status) query.set('status', params.status);
  if (params.camera_name) query.set('camera_name', params.camera_name);
  if (params.page) query.set('page', String(params.page));
  if (params.page_size) query.set('page_size', String(params.page_size));
  const qs = query.toString();
  return request<MqttInboxPage>(
    `/properties/${propertyId}/mqtt/inbox${qs ? `?${qs}` : ''}`,
    { signal },
  );
}

export function replayPropertyMqttDeadLetter(
  propertyId: number,
  inboxId: number,
): Promise<{ status: string; message: string }> {
  return request(`/properties/${propertyId}/mqtt/inbox/${inboxId}/replay`, {
    method: 'POST',
  });
}

export function replayAllPropertyMqttDeadLetters(
  propertyId: number,
): Promise<{ status: string; replayed_count: number }> {
  return request(`/properties/${propertyId}/mqtt/inbox/replay-dead-letters`, {
    method: 'POST',
  });
}
