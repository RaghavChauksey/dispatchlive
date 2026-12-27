export type AppRole = "customer" | "rider" | "admin";

export type OrderStatus =
  | "CREATED"
  | "ASSIGNED"
  | "ACCEPTED"
  | "ARRIVED_PICKUP"
  | "PICKED_UP"
  | "IN_TRANSIT"
  | "ARRIVED_DROP"
  | "DELIVERED"
  | "FAILED"
  | "CANCELLED";

export type DispatchMode = "manual" | "ai_suggest" | "ai_auto";

export interface AuthUserSession {
  id: string;
  org_id: string;
  email: string;
  full_name: string;
  role: string;
  roles: string[];
  rider_id?: string | null;
}

export interface TimelineStep {
  from_status: string | null;
  to_status: OrderStatus;
  actor_id: string;
  device_id: string | null;
  lat: number | null;
  lng: number | null;
  reason: string | null;
  created_at: string;
}

export interface OrderRecord {
  id: string;
  org_id: string;
  external_ref: string;
  customer_id: string;
  assigned_rider_id: string | null;
  status: OrderStatus;
  pickup_address: string;
  pickup_lat: number;
  pickup_lng: number;
  drop_address: string;
  drop_lat: number;
  drop_lng: number;
  customer_contact: string;
  weight_kg: number;
  volume_m3: number;
  fragile: boolean;
  temp_control: boolean;
  is_bulky?: boolean;
  narrow_lane?: boolean;
  urgency: string;
  cod_amount: number;
  cod_collected: boolean;
  estimated_price_inr?: number | null;
  price_breakdown?: {
    vehicle_type: string;
    base_fare_inr: number;
    distance_cost_inr: number;
    time_cost_inr: number;
    lateness_penalty_inr: number;
    batching_saving_inr: number;
    total_inr: number;
  } | null;
  notes: string | null;
  failure_reason: string | null;
  anomaly_flag: boolean;
  late_alert: boolean;
  sla_due_at: string | null;
  eta_minutes: number;
  assigned_route?: {
    route_id: string;
    label: string;
    distance_km: number;
    eta_min: number;
    traffic_delay_min: number;
    traffic_ratio: number;
    live_traffic: boolean;
    source: string;
    traffic_label?: string;
    includes_rider_approach?: boolean;
    polyline: [number, number][];
  } | null;
  customer_rating: number | null;
  customer_tip: number | null;
  customer_feedback: string | null;
  delivery_otp?: string;
  created_at: string;
  updated_at: string;
  events?: TimelineStep[];
}

export interface VehicleRecord {
  id: string;
  plate_number: string;
  vehicle_type: string;
  capacity_kg: number;
  capacity_vol: number;
  cold_chain: boolean;
}

export interface RiderRecord {
  id: string;
  user_id: string;
  name: string;
  on_shift: boolean;
  status: string;
  trust_score: number;
  cod_cap: number;
  current_cod: number;
  shift_hours_limit: number;
  shift_started_at?: string | null;
  last_lat: number | null;
  last_lng: number | null;
  last_ping_at: string | null;
  vehicle: VehicleRecord | null;
}

export interface RiderLocationRecord {
  rider_id: string;
  on_shift: boolean;
  status: string;
  lat: number | null;
  lng: number | null;
  last_ping_at: string | null;
  age_seconds: number | null;
  stale_gps_alert: boolean;
}

export interface RejectedRider {
  rider_id: string;
  rider_name: string;
  reasons: string[];
}

export interface DispatchSuggestion {
  order_id: string;
  rider_id: string;
  rider_name: string;
  vehicle_type: string;
  distance_km: number;
  pickup_distance_km: number;
  eta_minutes: number;
  predicted_score: number;
  confidence?: number;
  estimated_cost_inr: number;
  cost_breakdown?: Record<string, number>;
  solver_used?: string;
  model_version: string;
  route_id?: string;
  route_summary?: Record<string, unknown>;
  traffic_snapshot?: Record<string, unknown>;
  weather_snapshot?: Record<string, unknown>;
  safety_gates_fired?: string[];
  reason: string;
  features?: Record<string, number>;
  rejected_riders: RejectedRider[];
  alternatives?: { rider_id: string; rider_name: string; predicted_score: number; eta_minutes: number; pickup_distance_km: number }[];
}

export interface DispatchSuggestResponse {
  solver: string;
  ortools_available?: boolean;
  model_version: string;
  ml_loaded: boolean;
  suggestions: DispatchSuggestion[];
  unassigned: { order_id: string; reasons: string[]; explanation: string; rejected_riders?: RejectedRider[] }[];
  auto_applied?: number;
}

export interface DispatchLogRecord {
  id: string;
  order_id: string;
  rider_id: string | null;
  chosen_vehicle_type: string | null;
  mode: string;
  solver_used: string | null;
  model_version: string | null;
  predicted_score: number | null;
  predicted_eta_min: number | null;
  confidence: number | null;
  route_id: string | null;
  route_summary: Record<string, unknown> | null;
  traffic_snapshot: Record<string, unknown> | null;
  weather_snapshot: Record<string, unknown> | null;
  cost_breakdown: Record<string, number> | null;
  safety_gates_fired: string[] | null;
  shadow_prediction?: Record<string, unknown> | null;
  override_reason: string | null;
  reason: string | null;
  feature_snapshot: Record<string, number> | null;
  rejected_riders: RejectedRider[] | null;
  decided_by: string | null;
  created_at: string;
}

export interface AuditLogRecord {
  id: string;
  actor_id: string | null;
  actor_role: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  before_state: Record<string, unknown> | null;
  after_state: Record<string, unknown> | null;
  ip_address: string | null;
  created_at: string;
}

export interface ModelInfo {
  loaded: boolean;
  ortools_available?: boolean;
  data_origin?: string;
  suitability_deprecated?: boolean;
  version: string;
  algorithm: string;
  training_strategy: string;
  warning?: string;
  artifact_size_kb?: number;
  metrics?: {
    score_mae: number;
    score_r2: number;
    eta_mae_minutes: number;
    eta_r2: number;
  };
}

export interface AppNotification {
  id: string;
  channel: string;
  event_type: string;
  status: string;
  payload: {
    severity?: string;
    rider_name?: string;
    message?: string;
    lat?: number | null;
    lng?: number | null;
    order_id?: string;
  };
  created_at: string;
}

export interface CustomerSummary {
  id: string;
  full_name: string;
  email: string;
  phone_masked: string;
  order_count: number;
  delivered_count: number;
  is_active: boolean;
}

export interface CodDepositRecord {
  id: string;
  rider_id: string;
  amount: number;
  reference_note: string | null;
  status: string;
  created_at: string;
}

export interface RiderApplicationRecord {
  id: string;
  user_id: string;
  vehicle_type: string;
  plate_number: string;
  capacity_kg: number;
  cold_chain: boolean;
  status: string;
  created_at: string;
}

export interface ReportSummary {
  total_orders: number;
  delivered_orders: number;
  failed_orders: number;
  on_time_pct: number;
  total_distance_km: number;
  estimated_total_cost_usd: number;
  failed_reasons: Record<string, number>;
  cod_reconciliation: { expected: number; collected: number; pending: number };
  deliveries_per_rider: { rider_id: string; rider_name: string; deliveries: number; distance_km: number; estimated_cost_usd: number; current_cod: number }[];
}

export interface OrgSettings {
  id: string;
  name?: string;
  auto_assign_enabled: boolean;
  dispatch_mode: DispatchMode;
  location_retention_days: number;
}
