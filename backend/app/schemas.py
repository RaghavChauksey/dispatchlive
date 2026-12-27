from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    email: str
    password: str
    device_uid: str | None = None
    platform: str = "web"


class RegisterRequest(BaseModel):
    email: str
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    phone: str | None = None
    # Accepted only so old clients don't 422, ALWAYS ignored server-side (always creates customer)
    role: str | None = None
    device_uid: str | None = None
    platform: str = "web"


class StaffInviteCreate(BaseModel):
    email: str
    role: str = Field(pattern="^(admin|dispatcher|auditor|rider)$")
    expires_hours: int = Field(default=48, ge=1, le=336)


class InviteRegisterRequest(BaseModel):
    invite_token: str = Field(min_length=16)
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    phone: str | None = None
    device_uid: str | None = None
    platform: str = "web"


class RiderApplicationCreate(BaseModel):
    vehicle_type: str = "ev_scooter"
    plate_number: str = Field(min_length=3, max_length=50)
    capacity_kg: float = Field(gt=0, default=30.0)
    capacity_vol: float = Field(gt=0, default=0.4)
    cold_chain: bool = False
    license_number: str | None = None


class RiderEnrollUserRequest(BaseModel):
    user_id: str
    vehicle_type: str = "ev_scooter"
    plate_number: str = Field(min_length=2, max_length=50)
    capacity_kg: float = Field(gt=0, default=30.0)
    capacity_vol: float = Field(gt=0, default=0.4)
    cold_chain: bool = False
    switch_to_rider: bool = True


class RefreshRequest(BaseModel):
    refresh_token: str


class DeviceBindRequest(BaseModel):
    device_uid: str
    platform: str = "android"
    push_token: str | None = None


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: dict[str, Any]


class OrgCreate(BaseModel):
    name: str
    slug: str
    auto_assign_enabled: bool = False
    location_retention_days: int = 30


class OrgSettingsUpdate(BaseModel):
    auto_assign_enabled: bool | None = None
    dispatch_mode: str | None = Field(default=None, pattern="^(manual|ai_suggest|ai_auto)$")
    location_retention_days: int | None = Field(default=None, ge=1, le=365)


class UserCreate(BaseModel):
    email: str
    full_name: str
    password: str = Field(min_length=8)
    phone: str | None = None
    role: str
    org_id: str | None = None
    mfa_enabled: bool = False


class RoleChangeRequest(BaseModel):
    role: str


class VehicleCreate(BaseModel):
    plate_number: str
    vehicle_type: str
    capacity_kg: float = Field(gt=0, default=50.0)
    capacity_vol: float = Field(gt=0, default=1.0)
    cold_chain: bool = False
    base_fare_inr: float | None = Field(default=None, ge=0)
    cost_per_km_inr: float | None = Field(default=None, ge=0)
    cost_per_min_inr: float | None = Field(default=None, ge=0)


class CodDepositRequest(BaseModel):
    amount: float = Field(gt=0)
    reference_note: str | None = Field(default=None, max_length=250)


class RiderShiftRequest(BaseModel):
    on_shift: bool


class OrderItemIn(BaseModel):
    sku: str
    description: str
    quantity: int = Field(ge=1, default=1)
    weight_kg: float = Field(gt=0, default=0.5)


class OrderQuoteRequest(BaseModel):
    pickup_lat: float = Field(ge=-90, le=90)
    pickup_lng: float = Field(ge=-180, le=180)
    drop_lat: float = Field(ge=-90, le=90)
    drop_lng: float = Field(ge=-180, le=180)
    weight_kg: float = Field(gt=0, default=1.0)
    volume_m3: float = Field(gt=0, default=0.01)
    fragile: bool = False
    temp_control: bool = False
    is_bulky: bool = False
    narrow_lane: bool = False
    urgency: str = "normal"


class OrderCreate(BaseModel):
    external_ref: str | None = None
    customer_id: str | None = None
    pickup_address: str
    pickup_lat: float = Field(ge=-90, le=90)
    pickup_lng: float = Field(ge=-180, le=180)
    drop_address: str
    drop_lat: float = Field(ge=-90, le=90)
    drop_lng: float = Field(ge=-180, le=180)
    customer_contact: str
    weight_kg: float = Field(gt=0, default=1.0)
    volume_m3: float = Field(gt=0, default=0.01)
    fragile: bool = False
    temp_control: bool = False
    is_bulky: bool = False
    narrow_lane: bool = False
    urgency: str = "normal"
    cod_amount: float = Field(ge=0, default=0.0)
    notes: str | None = None
    sla_minutes: int = Field(ge=10, le=1440, default=60)
    items: list[OrderItemIn] = Field(default_factory=list)


class OrderUpdate(BaseModel):
    pickup_address: str | None = None
    drop_address: str | None = None
    weight_kg: float | None = Field(default=None, gt=0)
    volume_m3: float | None = Field(default=None, gt=0)
    fragile: bool | None = None
    temp_control: bool | None = None
    is_bulky: bool | None = None
    narrow_lane: bool | None = None
    urgency: str | None = None
    notes: str | None = None


class AssignOrderRequest(BaseModel):
    rider_id: str
    reason: str | None = None
    override: bool = False
    override_reason: str | None = None


class DispatchOfferRejectRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class DispatchPauseRequest(BaseModel):
    paused: bool


class StatusTransitionRequest(BaseModel):
    to_status: str
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    reason: str | None = None
    device_id: str | None = None
    otp: str | None = None
    photo_s3_key: str | None = None
    signature_data: str | None = None
    cod_confirmed: bool = False


class ProofUploadUrlRequest(BaseModel):
    filename: str
    content_type: str = "image/jpeg"


class ProofSubmitRequest(BaseModel):
    proof_type: str  # otp | photo | signature
    otp: str | None = None
    s3_key: str | None = None
    signature_data: str | None = None
    cod_confirmed: bool = False
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class LocationPingIn(BaseModel):
    seq: int = Field(ge=0)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    accuracy_m: float | None = None
    speed_mps: float | None = None
    heading: float | None = None
    battery_pct: float | None = Field(default=None, ge=0, le=100)
    recorded_at: datetime


class LocationBatchIn(BaseModel):
    rider_id: str | None = None
    device_id: str | None = None
    pings: list[LocationPingIn] = Field(min_length=1, max_length=500)


class DispatchSuggestRequest(BaseModel):
    order_ids: list[str] | None = None
    traffic_factor: float = Field(default=1.0, ge=0.5, le=5.0)
    weather_factor: float = Field(default=1.0, ge=0.5, le=5.0)
    auto_apply: bool = False


class OrderRatingRequest(BaseModel):
    rating: int = Field(ge=1, le=5)
    tip: float = Field(ge=0, le=5000, default=0.0)
    feedback: str | None = Field(default=None, max_length=500)


class DispatchApproveItem(BaseModel):
    order_id: str
    rider_id: str
    chosen_vehicle_type: str | None = None
    reason: str | None = None
    override_reason: str | None = None
    solver_used: str | None = None
    model_version: str | None = None
    predicted_score: float | None = None
    predicted_eta_min: int | None = None
    confidence: float | None = None
    route_id: str | None = None
    route_summary: dict[str, Any] | None = None
    traffic_snapshot: dict[str, Any] | None = None
    weather_snapshot: dict[str, Any] | None = None
    cost_breakdown: dict[str, Any] | None = None
    safety_gates_fired: list[str] | None = None
    shadow_prediction: dict[str, Any] | None = None
    feature_snapshot: dict[str, Any] | None = None
    rejected_riders: list[dict[str, Any]] | None = None


class DispatchApproveRequest(BaseModel):
    assignments: list[DispatchApproveItem] = Field(min_length=1)


class ModelVersionCreate(BaseModel):
    version: str = Field(min_length=2, max_length=80)
    data_origin: str = Field(default="baseline-synthetic", pattern="^(baseline-synthetic|real-outcomes)$")
    status: str = Field(default="shadow", pattern="^(shadow|active|archived|rolled_back)$")
    metrics: dict[str, Any] | None = None
    notes: str | None = Field(default=None, max_length=1000)
