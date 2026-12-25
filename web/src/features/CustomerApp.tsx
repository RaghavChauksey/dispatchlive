import { useEffect, useState } from "react";
import { Bell, CheckCircle2, Copy, Home, LogOut, MapPin, Package, ShieldCheck, Truck, User, X } from "lucide-react";
import { apiFetch } from "../api/client";
import { AppNotification, OrderRecord } from "../data/types";
import { AvatarWithPresenceDot, EmptyState, OrderTimeline, RatingStars, SkeletonLoader, StatusChip } from "../ui/components";
import { MapView, RouteOption } from "../ui/MapView";

interface Props {
  userName: string;
  userEmail: string;
  orders: OrderRecord[];
  loading: boolean;
  notifications: AppNotification[];
  dark: boolean;
  onToggleTheme: () => void;
  onRefresh: () => void;
  onMarkAllRead: () => void;
  onNotify: (msg: string) => void;
  onLogout: () => void;
}

type Tab = "home" | "create" | "track" | "orders" | "profile";

interface TrackingPayload {
  order_id: string;
  status: string;
  tracking_active: boolean;
  rider_location: { lat: number; lng: number; updated_at: string | null } | null;
  eta_minutes: number | null;
}

export function CustomerApp({
  userName,
  userEmail,
  orders,
  loading,
  notifications,
  dark,
  onToggleTheme,
  onRefresh,
  onMarkAllRead,
  onNotify,
  onLogout,
}: Props) {
  const [tab, setTab] = useState<Tab>("home");
  const [orderTab, setOrderTab] = useState<"active" | "completed" | "cancelled">("active");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [orderDetail, setOrderDetail] = useState<OrderRecord | null>(null);
  const [tracking, setTracking] = useState<TrackingPayload | null>(null);
  const [notifOpen, setNotifOpen] = useState(false);

  // Create order form
  const [pickupAddr, setPickupAddr] = useState("MG Road Hub, Bengaluru");
  const [pickupLat, setPickupLat] = useState("12.9716");
  const [pickupLng, setPickupLng] = useState("77.5946");
  const [dropAddr, setDropAddr] = useState("Indiranagar 12th Main, Bengaluru");
  const [dropLat, setDropLat] = useState("12.9784");
  const [dropLng, setDropLng] = useState("77.6408");
  const [contact, setContact] = useState("+919845000001");
  const [weight, setWeight] = useState(2.5);
  const [fragile, setFragile] = useState(false);
  const [tempControl, setTempControl] = useState(false);
  const [isBulky, setIsBulky] = useState(false);
  const [narrowLane, setNarrowLane] = useState(false);
  const [urgency, setUrgency] = useState("normal");
  const [priceQuote, setPriceQuote] = useState<{
    estimated_price_inr: number;
    vehicle_type: string;
    distance_km: number;
    eta_min: number;
    traffic_label?: string;
    breakdown: { base_fare_inr: number; distance_cost_inr: number; time_cost_inr: number; lateness_penalty_inr: number; total_inr: number };
  } | null>(null);
  const [quoting, setQuoting] = useState(false);

  useEffect(() => {
    if (tab !== "create") return;
    const pLat = Number(pickupLat), pLng = Number(pickupLng), dLat = Number(dropLat), dLng = Number(dropLng);
    if (![pLat, pLng, dLat, dLng].every((v) => Number.isFinite(v))) return;
    const timer = setTimeout(async () => {
      setQuoting(true);
      try {
        const q = await apiFetch<typeof priceQuote>("/api/v1/orders/quote", {
          method: "POST",
          body: JSON.stringify({
            pickup_lat: pLat,
            pickup_lng: pLng,
            drop_lat: dLat,
            drop_lng: dLng,
            weight_kg: Number(weight),
            fragile,
            temp_control: tempControl,
            is_bulky: isBulky,
            narrow_lane: narrowLane,
            urgency,
          }),
        });
        setPriceQuote(q);
      } catch {
        setPriceQuote(null);
      } finally {
        setQuoting(false);
      }
    }, 350);
    return () => clearTimeout(timer);
  }, [tab, pickupLat, pickupLng, dropLat, dropLng, weight, fragile, tempControl, isBulky, narrowLane, urgency]);
  const [codAmount, setCodAmount] = useState(0);
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [createdInfo, setCreatedInfo] = useState<{ ref: string; otp?: string; id: string } | null>(null);
  const [geoSuggestions, setGeoSuggestions] = useState<{ target: "pickup" | "drop"; items: { label: string; lat: number; lng: number }[] }>({ target: "drop", items: [] });
  const [routes, setRoutes] = useState<RouteOption[]>([]);
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null);
  const [trafficLabel, setTrafficLabel] = useState<string>("");

  async function searchGeocode(target: "pickup" | "drop", query: string) {
    if (query.trim().length < 3) {
      setGeoSuggestions({ target, items: [] });
      return;
    }
    try {
      const items = await apiFetch<{ label: string; lat: number; lng: number }[]>(`/api/v1/routing/geocode?q=${encodeURIComponent(query)}`);
      setGeoSuggestions({ target, items });
    } catch {
      setGeoSuggestions({ target, items: [] });
    }
  }

  async function loadRouteOptions() {
    try {
      const res = await apiFetch<{ traffic_label: string; routes: RouteOption[] }>("/api/v1/routing/routes", {
        method: "POST",
        body: JSON.stringify({
          pickup_lat: Number(pickupLat),
          pickup_lng: Number(pickupLng),
          drop_lat: Number(dropLat),
          drop_lng: Number(dropLng),
        }),
      });
      setRoutes(res.routes);
      setTrafficLabel(res.traffic_label);
      setSelectedRouteId(res.routes[0]?.route_id || null);
    } catch (e: any) {
      onNotify(e.message || "Could not load routes");
    }
  }

  // Rating state
  const [rating, setRating] = useState(5);
  const [tip, setTip] = useState(20);
  const [feedback, setFeedback] = useState("");

  // Rider application state
  const [applyOpen, setApplyOpen] = useState(false);
  const [appVehicle, setAppVehicle] = useState("ev_scooter");
  const [appPlate, setAppPlate] = useState("");
  const [appCapacity, setAppCapacity] = useState(30);
  const [appCold, setAppCold] = useState(false);

  const activeOrder = orders.find((o) => !["DELIVERED", "FAILED", "CANCELLED"].includes(o.status));
  const trackedId = selectedId || activeOrder?.id || orders[0]?.id || null;
  const unreadCount = notifications.filter((n) => n.status !== "read").length;

  useEffect(() => {
    if (tab !== "track" || !trackedId) return;
    let cancelled = false;
    const load = async () => {
      try {
        const [det, trk] = await Promise.all([
          apiFetch<OrderRecord>(`/api/v1/orders/${trackedId}`),
          apiFetch<TrackingPayload>(`/api/v1/orders/${trackedId}/tracking`),
        ]);
        if (!cancelled) {
          setOrderDetail(det);
          setTracking(trk);
        }
      } catch (e: any) {
        if (!cancelled) onNotify(e.message || "Failed to load tracking");
      }
    };
    load();
    const t = setInterval(load, 6000);
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, [tab, trackedId]);

  async function submitOrder() {
    setSubmitting(true);
    try {
      const created = await apiFetch<OrderRecord>("/api/v1/orders", {
        method: "POST",
        body: JSON.stringify({
          pickup_address: pickupAddr,
          pickup_lat: Number(pickupLat),
          pickup_lng: Number(pickupLng),
          drop_address: dropAddr,
          drop_lat: Number(dropLat),
          drop_lng: Number(dropLng),
          customer_contact: contact,
          weight_kg: Number(weight),
          fragile,
          temp_control: tempControl,
          is_bulky: isBulky,
          narrow_lane: narrowLane,
          urgency,
          cod_amount: Number(codAmount),
          notes: notes || null,
        }),
      });
      setCreatedInfo({ ref: created.external_ref, otp: created.delivery_otp, id: created.id });
      setSelectedId(created.id);
      onRefresh();
      onNotify(`Order ${created.external_ref} created!`);
    } catch (e: any) {
      onNotify(e.message || "Could not create order");
    } finally {
      setSubmitting(false);
    }
  }

  async function submitRating() {
    if (!orderDetail) return;
    try {
      await apiFetch(`/api/v1/orders/${orderDetail.id}/rate`, {
        method: "POST",
        body: JSON.stringify({ rating, tip, feedback: feedback || null }),
      });
      setOrderDetail({ ...orderDetail, customer_rating: rating, customer_tip: tip, customer_feedback: feedback });
      onNotify("Thanks for rating your delivery!");
      onRefresh();
    } catch (e: any) {
      onNotify(e.message || "Failed to submit rating");
    }
  }

  async function submitRiderApplication() {
    try {
      await apiFetch("/api/v1/riders/apply", {
        method: "POST",
        body: JSON.stringify({
          vehicle_type: appVehicle,
          plate_number: appPlate,
          capacity_kg: Number(appCapacity),
          cold_chain: appCold,
        }),
      });
      setApplyOpen(false);
      onNotify("Rider application submitted! An admin will review and approve it.");
    } catch (e: any) {
      onNotify(e.message || "Failed to submit application");
    }
  }

  async function exportMyData() {
    try {
      const data = await apiFetch<Record<string, unknown>>("/api/v1/privacy/export");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "dispatchlive-my-data.json";
      a.click();
      URL.revokeObjectURL(url);
      onNotify("Exported your personal data JSON.");
    } catch (e: any) {
      onNotify(e.message || "Export failed");
    }
  }

  return (
    <div className="mobile-frame">
      <div style={{ padding: "14px 16px", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
        <div>
          <div style={{ fontSize: 12, color: "var(--muted)" }}>Hi {userName.split(" ")[0]} 👋</div>
          <div style={{ display: "flex", alignItems: "center", gap: 4, fontWeight: 700, fontSize: 14 }}>
            <MapPin size={14} color="var(--primary)" /> DispatchLive Customer
          </div>
        </div>
        <button className="btn-ghost" style={{ position: "relative", padding: 8 }} onClick={() => setNotifOpen(true)} aria-label="Notifications">
          <Bell size={20} />
          {unreadCount > 0 && (
            <span style={{ position: "absolute", top: 4, right: 4, minWidth: 16, height: 16, borderRadius: 99, background: "var(--st-failed)", color: "#fff", fontSize: 10, fontWeight: 800, display: "grid", placeItems: "center", padding: "0 4px" }}>
              {unreadCount}
            </span>
          )}
        </button>
      </div>

      <div style={{ padding: "0 16px", display: "flex", flexDirection: "column", gap: 14, flex: 1 }}>
        {loading && <SkeletonLoader rows={3} />}

        {!loading && tab === "home" && (
          <>
            <div className="card" style={{ background: "linear-gradient(135deg, #3f51f5 0%, #5b6cf9 100%)", color: "#fff", border: "none" }}>
              <div style={{ fontSize: 18, fontWeight: 800 }}>Send a package</div>
              <div style={{ fontSize: 13, opacity: 0.9, margin: "4px 0 14px" }}>Real database order + live OTP tracking</div>
              <button style={{ width: "100%", background: "#fff", color: "#3f51f5", border: "none" }} onClick={() => { setCreatedInfo(null); setTab("create"); }}>
                Book Delivery Now
              </button>
            </div>

            {activeOrder && (
              <div className="card card-hover" style={{ cursor: "pointer" }} onClick={() => { setSelectedId(activeOrder.id); setTab("track"); }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                  <StatusChip status={activeOrder.status} pulse />
                  <span className="tabular" style={{ fontSize: 13, fontWeight: 700, color: "var(--secondary)" }}>ETA ~{activeOrder.eta_minutes}m</span>
                </div>
                <div style={{ fontWeight: 700, marginTop: 8 }}>{activeOrder.external_ref}</div>
                <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 2 }}>{activeOrder.drop_address}</div>
              </div>
            )}

            <div>
              <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 8 }}>Your Orders ({orders.length})</div>
              {orders.length === 0 ? (
                <EmptyState
                  title="No orders yet"
                  subtitle="Place your first delivery order to see it tracked live."
                  action={<button className="btn-primary" onClick={() => setTab("create")}>Create Order</button>}
                />
              ) : (
                orders.slice(0, 4).map((o) => (
                  <div key={o.id} className="card" style={{ marginBottom: 8, cursor: "pointer" }} onClick={() => { setSelectedId(o.id); setTab("track"); }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                      <strong>{o.external_ref}</strong>
                      <StatusChip status={o.status} />
                    </div>
                    <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>{o.drop_address}</div>
                  </div>
                ))
              )}
            </div>
          </>
        )}

        {tab === "create" && (
          <div className="fade-slide" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {createdInfo ? (
              <div className="card" style={{ textAlign: "center", padding: 24 }}>
                <CheckCircle2 size={48} color="var(--secondary)" />
                <h3>Order Placed!</h3>
                <div className="tabular" style={{ fontWeight: 700 }}>{createdInfo.ref}</div>
                {createdInfo.otp && (
                  <div className="card" style={{ marginTop: 12, background: "var(--primary-soft)", borderColor: "var(--primary)" }}>
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>Save your Delivery OTP (shown once on creation)</div>
                    <div className="tabular" style={{ fontSize: 22, fontWeight: 800, letterSpacing: 3 }}>{createdInfo.otp}</div>
                  </div>
                )}
                <button className="btn-primary" style={{ width: "100%", marginTop: 14 }} onClick={() => { setSelectedId(createdInfo.id); setTab("track"); }}>
                  Track Live Order
                </button>
              </div>
            ) : (
              <>
                <h3 style={{ margin: 0 }}>Create Delivery Order</h3>
                <div style={{ display: "flex", gap: 6 }}>
                  <input value={pickupAddr} onChange={(e) => setPickupAddr(e.target.value)} placeholder="Pickup address" />
                  <button style={{ flexShrink: 0, minHeight: 44 }} onClick={() => searchGeocode("pickup", pickupAddr)}>Find</button>
                </div>
                {geoSuggestions.target === "pickup" && geoSuggestions.items.length > 0 && (
                  <div className="card" style={{ padding: 6, display: "flex", flexDirection: "column", gap: 4 }}>
                    {geoSuggestions.items.map((g, i) => (
                      <button
                        key={i}
                        className="btn-ghost"
                        style={{ justifyContent: "flex-start", fontSize: 12, textAlign: "left" }}
                        onClick={() => {
                          setPickupAddr(g.label);
                          setPickupLat(String(g.lat));
                          setPickupLng(String(g.lng));
                          setGeoSuggestions({ target: "pickup", items: [] });
                        }}
                      >
                        {g.label}
                      </button>
                    ))}
                  </div>
                )}
                <div style={{ display: "flex", gap: 6 }}>
                  <input value={dropAddr} onChange={(e) => setDropAddr(e.target.value)} placeholder="Drop address" />
                  <button style={{ flexShrink: 0, minHeight: 44 }} onClick={() => searchGeocode("drop", dropAddr)}>Find</button>
                </div>
                {geoSuggestions.target === "drop" && geoSuggestions.items.length > 0 && (
                  <div className="card" style={{ padding: 6, display: "flex", flexDirection: "column", gap: 4 }}>
                    {geoSuggestions.items.map((g, i) => (
                      <button
                        key={i}
                        className="btn-ghost"
                        style={{ justifyContent: "flex-start", fontSize: 12, textAlign: "left" }}
                        onClick={() => {
                          setDropAddr(g.label);
                          setDropLat(String(g.lat));
                          setDropLng(String(g.lng));
                          setGeoSuggestions({ target: "drop", items: [] });
                        }}
                      >
                        {g.label}
                      </button>
                    ))}
                  </div>
                )}
                <button className="btn-primary" onClick={loadRouteOptions}>Preview Routes &amp; ETA</button>
                {routes.length > 0 && (
                  <>
                    <MapView
                      riders={[]}
                      routes={routes}
                      selectedRouteId={selectedRouteId}
                      onSelectRoute={setSelectedRouteId}
                      height={190}
                    />
                    <div className="chip" style={{ background: "var(--primary-soft)", color: "var(--primary)", fontSize: 11 }}>
                      {trafficLabel}
                    </div>
                    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                      {routes.map((rt) => (
                        <button
                          key={rt.route_id}
                          onClick={() => setSelectedRouteId(rt.route_id)}
                          className="card"
                          style={{
                            justifyContent: "space-between",
                            padding: 10,
                            borderColor: selectedRouteId === rt.route_id ? "var(--primary)" : "var(--border)",
                            background: selectedRouteId === rt.route_id ? "var(--primary-soft)" : "var(--surface)",
                          }}
                        >
                          <span style={{ fontWeight: 700, fontSize: 13 }}>{rt.label}</span>
                          <span className="tabular" style={{ fontSize: 12 }}>
                            {rt.distance_km} km • ~{rt.eta_min} min
                          </span>
                        </button>
                      ))}
                    </div>
                  </>
                )}
                <input value={contact} onChange={(e) => setContact(e.target.value)} placeholder="Contact phone" />
                <label style={{ fontSize: 12, color: "var(--muted)" }}>Weight: <strong className="tabular">{weight} kg</strong></label>
                <input type="range" min={0.5} max={100} step={0.5} value={weight} onChange={(e) => setWeight(Number(e.target.value))} style={{ padding: 0, minHeight: 28 }} />
                <div className="card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <label style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                    <span>Fragile handling</span>
                    <input type="checkbox" checked={fragile} onChange={(e) => setFragile(e.target.checked)} style={{ width: 18, minHeight: 18 }} />
                  </label>
                  <label style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                    <span>Temperature control (cold chain)</span>
                    <input type="checkbox" checked={tempControl} onChange={(e) => setTempControl(e.target.checked)} style={{ width: 18, minHeight: 18 }} />
                  </label>
                  <label style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                    <span>Bulky item (furniture/appliance → tempo/truck)</span>
                    <input type="checkbox" checked={isBulky} onChange={(e) => { setIsBulky(e.target.checked); if (e.target.checked) setNarrowLane(false); }} style={{ width: 18, minHeight: 18 }} />
                  </label>
                  <label style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                    <span>Narrow lane / congested market (2-wheeler only)</span>
                    <input type="checkbox" checked={narrowLane} onChange={(e) => { setNarrowLane(e.target.checked); if (e.target.checked) setIsBulky(false); }} style={{ width: 18, minHeight: 18 }} />
                  </label>
                </div>
                <select value={urgency} onChange={(e) => setUrgency(e.target.value)}>
                  <option value="normal">Normal</option>
                  <option value="high">High</option>
                  <option value="urgent">Urgent</option>
                  <option value="critical">Critical</option>
                </select>
                <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 12, fontWeight: 600 }}>
                  Optional COD amount to collect on delivery (₹, 0 = prepaid)
                  <input type="number" min={0} value={codAmount} onChange={(e) => setCodAmount(Number(e.target.value))} placeholder="COD amount (₹)" />
                </label>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Optional delivery notes" />
                <div className="card" style={{ background: "var(--primary-soft)", borderColor: "var(--primary)", padding: 12 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <span style={{ fontSize: 12, fontWeight: 700, color: "var(--primary)" }}>Auto-Calculated Delivery Price</span>
                    <strong className="tabular" style={{ fontSize: 20, color: "var(--primary)" }}>
                      {quoting ? "..." : priceQuote ? `₹${priceQuote.estimated_price_inr.toFixed(0)}` : "—"}
                    </strong>
                  </div>
                  {priceQuote && (
                    <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>
                      {priceQuote.vehicle_type} • {priceQuote.distance_km} km • ~{priceQuote.eta_min} min
                      <br />
                      Base ₹{priceQuote.breakdown.base_fare_inr} + Dist ₹{priceQuote.breakdown.distance_cost_inr.toFixed(0)} + Time ₹{priceQuote.breakdown.time_cost_inr.toFixed(0)}
                      {priceQuote.breakdown.lateness_penalty_inr > 0 ? ` + Express ₹${priceQuote.breakdown.lateness_penalty_inr.toFixed(0)}` : ""}
                    </div>
                  )}
                </div>
                <button className="btn-teal" disabled={submitting} onClick={submitOrder}>
                  {submitting ? "Placing Order..." : priceQuote ? `Confirm & Place Order • ₹${priceQuote.estimated_price_inr.toFixed(0)}` : "Confirm & Place Order"}
                </button>
              </>
            )}
          </div>
        )}

        {tab === "track" && (
          !trackedId ? (
            <EmptyState title="No order selected" subtitle="Create or pick an order to track." />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <MapView
                riders={[]}
                focusOrder={orderDetail}
                customerRiderPin={tracking?.tracking_active ? tracking.rider_location : null}
                routes={orderDetail?.assigned_route ? [orderDetail.assigned_route as RouteOption] : []}
                selectedRouteId={orderDetail?.assigned_route?.route_id || null}
                height={220}
              />
              {orderDetail?.assigned_route && (
                <div className="chip" style={{ background: "var(--primary-soft)", color: "var(--primary)", fontSize: 11 }}>
                  Fastest path plotted • {orderDetail.assigned_route.distance_km} km • ~{orderDetail.assigned_route.eta_min} min • {orderDetail.assigned_route.traffic_label || orderDetail.assigned_route.source}
                </div>
              )}
              {orderDetail && (
                <div className="sheet">
                  <div className="sheet-handle" />
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <div>
                      <div style={{ fontSize: 12, color: "var(--muted)" }}>{orderDetail.external_ref}</div>
                      <div className="tabular" style={{ fontSize: 20, fontWeight: 800 }}>
                        {orderDetail.status === "DELIVERED"
                          ? "Delivered!"
                          : tracking?.tracking_active
                          ? `Live ETA ~${tracking.eta_minutes ?? orderDetail.eta_minutes}m`
                          : "Awaiting pickup"}
                      </div>
                    </div>
                    <StatusChip status={orderDetail.status} pulse={!["DELIVERED", "FAILED", "CANCELLED"].includes(orderDetail.status)} />
                  </div>
                  <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 8 }}>
                    {orderDetail.pickup_address} → {orderDetail.drop_address}
                  </div>
                  {orderDetail.delivery_otp && orderDetail.status !== "DELIVERED" && (
                    <div className="card" style={{ marginTop: 10, display: "flex", justifyContent: "space-between", alignItems: "center", background: "var(--primary-soft)", borderColor: "var(--primary)" }}>
                      <div className="tabular" style={{ fontWeight: 800, fontSize: 20 }}>{orderDetail.delivery_otp}</div>
                      <button style={{ minHeight: 34, padding: "4px 10px" }} onClick={() => navigator.clipboard?.writeText(orderDetail.delivery_otp || "")}>
                        <Copy size={14} /> Copy
                      </button>
                    </div>
                  )}

                  {orderDetail.status === "DELIVERED" && (
                    <div className="card" style={{ marginTop: 12 }}>
                      <div style={{ fontWeight: 700, marginBottom: 6 }}>
                        {orderDetail.customer_rating ? `Rated ${orderDetail.customer_rating}/5 (Tip ₹${orderDetail.customer_tip || 0})` : "Rate your delivery"}
                      </div>
                      {!orderDetail.customer_rating && (
                        <>
                          <RatingStars value={rating} onChange={setRating} />
                          <div style={{ display: "flex", gap: 6, margin: "8px 0" }}>
                            {[0, 20, 50, 100].map((t) => (
                              <button key={t} className={tip === t ? "btn-teal" : undefined} style={{ flex: 1, minHeight: 34, fontSize: 12 }} onClick={() => setTip(t)}>
                                {t === 0 ? "No tip" : `₹${t}`}
                              </button>
                            ))}
                          </div>
                          <input value={feedback} onChange={(e) => setFeedback(e.target.value)} placeholder="Optional feedback" style={{ marginBottom: 8 }} />
                          <button className="btn-primary" style={{ width: "100%" }} onClick={submitRating}>Submit Rating</button>
                        </>
                      )}
                    </div>
                  )}

                  {orderDetail.events && (
                    <div style={{ marginTop: 14 }}>
                      <OrderTimeline steps={orderDetail.events} current={orderDetail.status} />
                    </div>
                  )}
                </div>
              )}
            </div>
          )
        )}

        {tab === "orders" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {(["active", "completed", "cancelled"] as const).map((t) => (
                <button key={t} className={orderTab === t ? "btn-primary" : undefined} style={{ flex: "1 1 90px", fontSize: 12, textTransform: "capitalize" }} onClick={() => setOrderTab(t)}>
                  {t}
                </button>
              ))}
            </div>
            {orders
              .filter((o) =>
                orderTab === "active"
                  ? !["DELIVERED", "FAILED", "CANCELLED"].includes(o.status)
                  : orderTab === "completed"
                  ? o.status === "DELIVERED"
                  : o.status === "CANCELLED" || o.status === "FAILED"
              )
              .map((o) => (
                <div key={o.id} className="card card-hover" style={{ cursor: "pointer" }} onClick={() => { setSelectedId(o.id); setTab("track"); }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <strong>{o.external_ref}</strong>
                    <StatusChip status={o.status} />
                  </div>
                  <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>{o.pickup_address} → {o.drop_address}</div>
                </div>
              ))}
          </div>
        )}

        {tab === "profile" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="card" style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <AvatarWithPresenceDot name={userName} online />
              <div>
                <div style={{ fontWeight: 700 }}>{userName}</div>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>{userEmail}</div>
              </div>
            </div>
            <button className="card" style={{ justifyContent: "space-between" }} onClick={() => setApplyOpen(true)}>
              <span style={{ display: "flex", alignItems: "center", gap: 8 }}><Truck size={16} /> Apply to become a Delivery Rider</span>
              <span>→</span>
            </button>
            <button className="card" style={{ justifyContent: "space-between" }} onClick={exportMyData}>
              <span style={{ display: "flex", alignItems: "center", gap: 8 }}><ShieldCheck size={16} /> Download my data (Privacy)</span>
              <span>JSON</span>
            </button>
            <button className="card" style={{ justifyContent: "space-between" }} onClick={onToggleTheme}>
              <span>Theme mode</span>
              <span>{dark ? "Dark" : "Light"}</span>
            </button>
            <button className="btn-danger" style={{ width: "100%" }} onClick={onLogout}>
              <LogOut size={16} /> Sign out
            </button>
          </div>
        )}
      </div>

      {applyOpen && (
        <div className="modal-backdrop">
          <div className="card" style={{ width: "min(380px, 94vw)", display: "flex", flexDirection: "column", gap: 10 }}>
            <h3 style={{ margin: 0 }}>Apply as a Delivery Rider</h3>
            <select value={appVehicle} onChange={(e) => setAppVehicle(e.target.value)}>
              <option value="ev_scooter">EV Scooter</option>
              <option value="motorbike">Motorbike</option>
              <option value="bicycle">Bicycle</option>
              <option value="tempo">3-Wheeler Tempo</option>
              <option value="refrigerated_van">Refrigerated Van</option>
            </select>
            <input value={appPlate} onChange={(e) => setAppPlate(e.target.value)} placeholder="Vehicle plate number (e.g. KA-01-EV-1234)" />
            <input type="number" value={appCapacity} onChange={(e) => setAppCapacity(Number(e.target.value))} placeholder="Capacity (kg)" />
            <label style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
              <span>Cold-chain / insulated storage</span>
              <input type="checkbox" checked={appCold} onChange={(e) => setAppCold(e.target.checked)} style={{ width: 18, minHeight: 18 }} />
            </label>
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
              <button onClick={() => setApplyOpen(false)}>Cancel</button>
              <button className="btn-teal" onClick={submitRiderApplication} disabled={!appPlate.trim()}>Submit Application</button>
            </div>
          </div>
        </div>
      )}

      {notifOpen && (
        <div className="drawer fade-slide" style={{ width: "min(380px, 100vw)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <h3 style={{ margin: 0 }}>Notifications</h3>
            <div style={{ display: "flex", gap: 6 }}>
              {unreadCount > 0 && <button style={{ minHeight: 32, padding: "4px 8px", fontSize: 11 }} onClick={onMarkAllRead}>Mark all read</button>}
              <button className="btn-ghost" style={{ minHeight: 32, padding: 6 }} onClick={() => setNotifOpen(false)}><X size={18} /></button>
            </div>
          </div>
          {notifications.length === 0 ? (
            <div className="card" style={{ color: "var(--muted)", fontSize: 13 }}>No notifications yet.</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {notifications.map((n) => (
                <div key={n.id} className="card" style={{ padding: 12, borderColor: n.status !== "read" ? "var(--primary)" : "var(--border)" }}>
                  <div style={{ fontWeight: 700, fontSize: 13 }}>{n.event_type}</div>
                  <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>{n.payload?.message || "Order update"}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <nav className="mobile-nav" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
        <button className={tab === "home" ? "active" : ""} onClick={() => setTab("home")}><Home size={18} />Home</button>
        <button className={tab === "create" ? "active" : ""} onClick={() => setTab("create")}><Package size={18} />Send</button>
        <button className={tab === "track" ? "active" : ""} onClick={() => setTab("track")}><MapPin size={18} />Track</button>
        <button className={tab === "profile" ? "active" : ""} onClick={() => setTab("profile")}><User size={18} />Profile</button>
      </nav>
    </div>
  );
}
