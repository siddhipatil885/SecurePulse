export type CaseSource = 'camera' | 'reporter';
export interface Assignment {
  id: number; status: string; marshal_profile_id: number; version: number;
  team_key?: string | null; team_role?: string | null; required_capabilities?: string[];
  team_members?: { assignment_id: number; marshal_profile_id: number; name: string | null; status: string; role: string | null }[];
  offered_at: string; expires_at: string; accepted_at: string | null; closed_at: string | null;
  responder_location?: {
    latitude: number; longitude: number; accuracy_m: number | null;
    heading: number | null; speed_mps: number | null; updated_at: string;
    distance_m?: number | null; eta_seconds?: number | null;
    eta_source?: 'road_route' | 'gps_speed' | 'urban_fallback' | null;
    route_coordinates?: { latitude: number; longitude: number }[] | null;
  } | null;
}
export interface CaseSummary {
  key: string; source: CaseSource; source_id: number; property_id: number;
  incident_type: string; status: string; source_status: string; severity: string | null;
  priority: string; recommended_action: string;
  occurred_at: string; description: string | null; camera_id: number | null;
  latest_assignment: Assignment | null;
}
export interface CaseDetail extends CaseSummary {
  location: { address: string | null; source: 'property' | 'reporter'; latitude: number | null; longitude: number | null; accuracy_metres: number | null; reporter_latitude: number | null; reporter_longitude: number | null; reporter_accuracy_metres: number | null; reporter_recorded_at: string | null };
  property_name: string | null; property_address: string | null;
  reporter_name: string | null; reporter_email: string | null;
  confidence: number | null; zone: string | null; allowed_actions: string[]; dispatch_allowed: boolean;
  acknowledgement_due_at?: string | null; acknowledged_at?: string | null;
}
export interface TimelineItem {
  key: string; kind: string; previous_status: string | null; status: string;
  actor_subject: string; reason: string | null; occurred_at: string; assignment_id: number | null;
}
export interface CaseEvidence {
  id: number; kind: string; media_type: string | null; original_filename: string | null;
  byte_size: number | null; occurred_at: string; source?: 'incident' | 'marshal'; assignment_id?: number | null;
}
export interface Marshal { id: number; name: string | null; service_area: string | null; capacity: number; capabilities?: string[] }
export interface MarshalFleet { marshal_profile_id: number; name: string | null; service_area: string | null; active: boolean; verification_status: string; on_duty: boolean; available: boolean; availability_updated_at: string | null; capabilities: string[]; assignments: { id: number; source: CaseSource; source_id: number; status: string; team_key: string | null }[]; current_location: { latitude: number; longitude: number; accuracy_m: number | null; updated_at: string } | null }
export interface Page<T> { items: T[]; total: number; page: number; page_size: number }
export interface CaseOverview { total: number; active: number; by_source: Record<CaseSource, number> }
export const casePath = (propertyId: number, item: Pick<CaseSummary, 'source' | 'source_id'>) =>
  `/properties/${propertyId}/cases/${item.source}/${item.source_id}`;
