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

export interface VehicleOption {
  id: string;
  name: string;
  icon: string;
  capacityKg: number;
  etaMin: number;
  priceInr: number;
  tag?: "Best value" | "Fastest" | "Eco";
  coldChain: boolean;
  closedBox: boolean;
  eligible: boolean;
  disabledReason?: string;
}

export interface TimelineStep {
  status: OrderStatus;
  label: string;
  timestamp?: string;
  note?: string;
}

export interface OrderItem {
  id: string;
  ref: string;
  customerName: string;
  customerPhone: string;
  pickup: string;
  pickupLat: number;
  pickupLng: number;
  drop: string;
  dropLat: number;
  dropLng: number;
  status: OrderStatus;
  category: string;
  weightKg: number;
  size: "S" | "M" | "L" | "XL" | "Bulky";
  fragile: boolean;
  tempControl: boolean;
  weatherSensitive: boolean;
  urgency: "instant" | "express" | "same_day" | "standard";
  priceInr: number;
  codAmount: number;
  codCollected: boolean;
  otp: string;
  assignedRiderId: string | null;
  assignedRiderName: string | null;
  etaMinutes: number;
  lateAlert: boolean;
  distanceKm: number;
  createdAt: string;
  podPhoto?: string;
  timeline: TimelineStep[];
}

export interface RiderInfo {
  id: string;
  name: string;
  phone: string;
  vehicleType: string;
  vehicleIcon: string;
  plate: string;
  capacityKg: number;
  coldChain: boolean;
  closedBox: boolean;
  onShift: boolean;
  status: "available" | "busy" | "offline";
  lat: number;
  lng: number;
  batteryPct: number;
  rangeKm: number;
  rating: number;
  completionRate: number;
  cancelRate: number;
  trustScore: number;
  codHeld: number;
  codCap: number;
  activeOrders: number;
  staleGps: boolean;
  docsVerified: boolean;
  shiftHoursLeft: number;
  deliveriesToday: number;
  earningsToday: number;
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
  pickup_distance_km: number;
  distance_km: number;
  eta_minutes: number;
  predicted_score: number;
  estimated_cost_inr: number;
  model_version: string;
  reason: string;
  rejected_riders: RejectedRider[];
  alternatives: {
    rider_id: string;
    rider_name: string;
    predicted_score: number;
    eta_minutes: number;
    pickup_distance_km: number;
    reason: string;
  }[];
}

export interface DispatchDecisionLogEntry {
  id: string;
  order_id: string;
  order_ref: string;
  rider_id: string | null;
  rider_name: string | null;
  mode: "manual" | "ai_auto" | "ai_suggested_approved" | "ai_unassigned";
  model_version: string | null;
  predicted_score: number | null;
  predicted_eta_min: number | null;
  reason: string;
  decided_by: string;
  rejected_riders?: RejectedRider[];
  created_at: string;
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

export interface ModelInfo {
  loaded: boolean;
  version: string;
  algorithm: string;
  training_strategy: string;
  artifact_size_kb?: number;
  metrics?: {
    score_mae: number;
    score_r2: number;
    eta_mae_minutes: number;
    eta_r2: number;
  };
  feature_importances?: Record<string, number>;
}
