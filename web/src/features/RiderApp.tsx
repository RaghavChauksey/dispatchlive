import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Bell, CheckCircle2, Home, ListChecks, LogOut, Navigation, ShieldAlert, User, X } from "lucide-react";
import { apiFetch } from "../api/client";
import { countPendingPings, enqueuePing, getPendingPings, removePings } from "../api/offlineQueue";
import { AppNotification, OrderRecord, OrderStatus, RiderRecord } from "../data/types";
import { EmptyState, LocationSharingPill, OfflineBanner, StatusChip, SwipeToConfirmButton } from "../ui/components";
import { MapView, RouteOption } from "../ui/MapView";
import { PrivacyModal } from "../ui/PrivacyModal";

interface Props {
  riderProfile: RiderRecord | null;
  orders: OrderRecord[];
  notifications: AppNotification[];
  onRefresh: () => void;
  onSendSos: (message: string, lat: number, lng: number) => Promise<boolean>;
  onMarkAllRead: () => void;
  onNotify: (msg: string) => void;
  onLogout: () => void;
}

const NEXT_STEP: Partial<Record<OrderStatus, { status: OrderStatus; label: string }>> = {
  ASSIGNED: { status: "ACCEPTED", label: "Swipe to Accept Order" },
  ACCEPTED: { status: "ARRIVED_PICKUP", label: "Swipe: Arrived at Pickup" },
  ARRIVED_PICKUP: { status: "PICKED_UP", label: "Swipe: Parcel Picked Up" },
  PICKED_UP: { status: "IN_TRANSIT", label: "Swipe: Start Delivery" },
  IN_TRANSIT: { status: "ARRIVED_DROP", label: "Swipe: Arrived at Drop" },
  ARRIVED_DROP: { status: "DELIVERED", label: "Swipe: Mark Delivered" },
};

export function RiderApp({
  riderProfile,
  orders,
  notifications,
  onRefresh,
  onSendSos,
  onMarkAllRead,
  onNotify,
  onLogout,
}: Props) {
  const [tab, setTab] = useState<"home" | "active" | "profile">("home");
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);
  const [queuedCount, setQueuedCount] = useState(0);
  const [geofenceHint, setGeofenceHint] = useState<string | null>(null);
  const [otpEntry, setOtpEntry] = useState("");
  const [photoFile, setPhotoFile] = useState<File | null>(null);
  const [codChecked, setCodChecked] = useState(false);
  const [sosOpen, setSosOpen] = useState(false);
  const [sosMsg, setSosMsg] = useState("Emergency — need immediate assistance");
  const [sosSending, setSosSending] = useState(false);
  const [sosSentAt, setSosSentAt] = useState<string | null>(null);
  const [notifOpen, setNotifOpen] = useState(false);
  const [depositOpen, setDepositOpen] = useState(false);
  const [depositAmt, setDepositAmt] = useState("");
  const [depositNote, setDepositNote] = useState("Cash handed over at hub");
  const onShift = Boolean(riderProfile?.on_shift);
  const consentKey = `dispatchlive_gps_consent_${riderProfile?.id || "anon"}`;
  const [gpsConsentOpen, setGpsConsentOpen] = useState(false);
  const [privacyOpen, setPrivacyOpen] = useState(false);
  const [hasGpsConsent, setHasGpsConsent] = useState<boolean>(() => {
    try {
      return localStorage.getItem(consentKey) === "true";
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      setHasGpsConsent(localStorage.getItem(consentKey) === "true");
    } catch {
      setHasGpsConsent(false);
    }
  }, [consentKey]);
  const [incomingOffer, setIncomingOffer] = useState<{
    id: string;
    order_id: string;
    attempt_number: number;
    eta_minutes: number | null;
    expires_at: string;
  } | null>(null);
  const [offerSecsLeft, setOfferSecsLeft] = useState(0);
  const [rejectReason, setRejectReason] = useState("Busy / too far");

  useEffect(() => {
    if (!onShift) {
      setIncomingOffer(null);
      return;
    }
    const pollOffers = async () => {
      try {
        const list = await apiFetch<
          { id: string; order_id: string; attempt_number: number; eta_minutes: number | null; expires_at: string }[]
        >("/api/v1/dispatch/offers?status=pending");
        setIncomingOffer(list.length > 0 ? list[0] : null);
      } catch {
        // ignore transient errors
      }
    };
    pollOffers();
    const t = setInterval(pollOffers, 5000);
    return () => clearInterval(t);
  }, [onShift]);

  useEffect(() => {
    if (!incomingOffer) {
      setOfferSecsLeft(0);
      return;
    }
    const tick = () => {
      const rem = Math.max(0, Math.ceil((new Date(incomingOffer.expires_at).getTime() - Date.now()) / 1000));
      setOfferSecsLeft(rem);
      if (rem === 0) setIncomingOffer(null);
    };
    tick();
    const t = setInterval(tick, 1000);
    return () => clearInterval(t);
  }, [incomingOffer]);

  async function acceptIncomingOffer() {
    if (!incomingOffer) return;
    try {
      await apiFetch(`/api/v1/dispatch/offers/${incomingOffer.id}/accept`, { method: "POST" });
      setIncomingOffer(null);
      onRefresh();
      setTab("active");
      onNotify("Offer accepted! Fastest route plotted.");
    } catch (e: any) {
      onNotify(e.message || "Could not accept offer");
      setIncomingOffer(null);
    }
  }

  async function rejectIncomingOffer() {
    if (!incomingOffer) return;
    try {
      await apiFetch(`/api/v1/dispatch/offers/${incomingOffer.id}/reject`, {
        method: "POST",
        body: JSON.stringify({ reason: rejectReason }),
      });
      setIncomingOffer(null);
      onRefresh();
      onNotify("Offer declined — re-assigning to another rider.");
    } catch (e: any) {
      onNotify(e.message || "Could not decline offer");
      setIncomingOffer(null);
    }
  }

  async function submitCodDeposit() {
    if (!riderProfile) return;
    const amt = Number(depositAmt);
    if (!amt || amt <= 0) return;
    try {
      await apiFetch(`/api/v1/riders/${riderProfile.id}/cod/deposit`, {
        method: "POST",
        body: JSON.stringify({ amount: amt, reference_note: depositNote }),
      });
      setDepositOpen(false);
      setDepositAmt("");
      onNotify("COD deposit submitted for admin approval.");
    } catch (e: any) {
      onNotify(e.message || "Deposit request failed");
    }
  }
  const sigCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const drawing = useRef(false);
  const [hasSig, setHasSig] = useState(false);
  const seqRef = useRef(Math.floor(Date.now() / 1000));

  const activeOrder =
    (selectedOrderId ? orders.find((o) => o.id === selectedOrderId) : undefined) ||
    orders.find((o) => !["DELIVERED", "FAILED", "CANCELLED"].includes(o.status));
  const unreadCount = notifications.filter((n) => n.status !== "read").length;
  const codRatio = Math.min(1, (riderProfile?.current_cod || 0) / Math.max(1, riderProfile?.cod_cap || 1));
  const codColor = codRatio >= 0.85 ? "var(--st-failed)" : codRatio >= 0.6 ? "var(--st-at-pickup)" : "var(--secondary)";

  // Real browser Geolocation -> IndexedDB offline queue -> batched /api/v1/locations/batch
  useEffect(() => {
    if (!onShift || !navigator.geolocation) return;

    const flush = async () => {
      const pending = await getPendingPings(50);
      setQueuedCount(pending.length);
      if (pending.length === 0) return;
      try {
        const res = await apiFetch<{ inserted: number; duplicates: number; geofence_suggestions: { suggested_status: string; distance_m: number }[] }>(
          "/api/v1/locations/batch",
          { method: "POST", body: JSON.stringify({ pings: pending }) }
        );
        await removePings(pending.map((p) => p.seq));
        setQueuedCount(await countPendingPings());
        if (res.geofence_suggestions?.length > 0) {
          const g = res.geofence_suggestions[0];
          setGeofenceHint(`Within ${g.distance_m}m — suggested: ${g.suggested_status}`);
        }
      } catch {
        // Keep queued in IndexedDB until network returns
      }
    };

    const watchId = navigator.geolocation.watchPosition(
      async (pos) => {
        seqRef.current += 1;
        await enqueuePing({
          seq: seqRef.current,
          lat: pos.coords.latitude,
          lng: pos.coords.longitude,
          accuracy_m: pos.coords.accuracy,
          speed_mps: pos.coords.speed ?? 0,
          heading: pos.coords.heading ?? 0,
          battery_pct: 80,
          recorded_at: new Date(pos.timestamp).toISOString(),
        });
        await flush();
      },
      () => {},
      { enableHighAccuracy: true, maximumAge: 5000 }
    );

    const retry = setInterval(flush, 10000);
    return () => {
      navigator.geolocation.clearWatch(watchId);
      clearInterval(retry);
    };
  }, [onShift]);

  async function applyShiftToggle(targetOnline: boolean) {
    try {
      await apiFetch("/api/v1/riders/shift", {
        method: "POST",
        body: JSON.stringify({ on_shift: targetOnline }),
      });
      onRefresh();
      onNotify(targetOnline ? "You are ONLINE — location sharing enabled." : "You are OFFLINE — tracking stopped.");
    } catch (e: any) {
      onNotify(e.message || "Shift toggle failed");
    }
  }

  async function toggleShift() {
    if (!onShift && !hasGpsConsent) {
      setGpsConsentOpen(true);
      return;
    }
    await applyShiftToggle(!onShift);
  }

  async function acceptGpsConsentAndGoOnline() {
    try {
      localStorage.setItem(consentKey, "true");
    } catch {
      // ignore storage quota errors
    }
    setHasGpsConsent(true);
    setGpsConsentOpen(false);
    await applyShiftToggle(true);
  }

  async function advanceOrder(order: OrderRecord, next: OrderStatus, reason?: string) {
    try {
      let photoKey: string | undefined;
      let signatureData: string | undefined;

      if (next === "DELIVERED") {
        if (photoFile) {
          const up = await apiFetch<{ upload_url: string; s3_key: string }>(`/api/v1/orders/${order.id}/proof/upload-url`, {
            method: "POST",
            body: JSON.stringify({ filename: photoFile.name, content_type: photoFile.type || "image/jpeg" }),
          });
          // Perform real S3 PUT upload when backend returns a real presigned URL (skip only in local mock mode)
          if (up.upload_url && !up.upload_url.includes("mock=true")) {
            const putResp = await fetch(up.upload_url, {
              method: "PUT",
              headers: { "Content-Type": photoFile.type || "image/jpeg" },
              body: photoFile,
            });
            if (!putResp.ok) {
              throw new Error(`Photo upload failed (HTTP ${putResp.status})`);
            }
          }
          photoKey = up.s3_key;
        }
        if (hasSig && sigCanvasRef.current) {
          signatureData = sigCanvasRef.current.toDataURL("image/png");
        }
      }

      await apiFetch(`/api/v1/orders/${order.id}/status`, {
        method: "POST",
        body: JSON.stringify({
          to_status: next,
          lat: riderProfile?.last_lat ?? undefined,
          lng: riderProfile?.last_lng ?? undefined,
          reason,
          otp: next === "DELIVERED" && otpEntry.trim() ? otpEntry.trim() : undefined,
          photo_s3_key: photoKey,
          signature_data: signatureData,
          cod_confirmed: codChecked,
        }),
      });
      setOtpEntry("");
      setPhotoFile(null);
      setCodChecked(false);
      setHasSig(false);
      setGeofenceHint(null);
      onRefresh();
      onNotify(`Order updated to ${next}`);
    } catch (e: any) {
      onNotify(e.message || "Status update rejected");
    }
  }

  async function confirmSendSos() {
    setSosSending(true);
    let lat = riderProfile?.last_lat ?? 12.9716;
    let lng = riderProfile?.last_lng ?? 77.5946;
    if (navigator.geolocation) {
      await new Promise<void>((resolve) => {
        navigator.geolocation.getCurrentPosition(
          (pos) => {
            lat = pos.coords.latitude;
            lng = pos.coords.longitude;
            resolve();
          },
          () => resolve(),
          { timeout: 2500 }
        );
      });
    }
    const ok = await onSendSos(sosMsg, lat, lng);
    setSosSending(false);
    setSosOpen(false);
    if (ok) {
      if (navigator.vibrate) navigator.vibrate([120, 60, 120]);
      setSosSentAt(`${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} (${lat.toFixed(4)}, ${lng.toFixed(4)})`);
    }
  }

  return (
    <div className="mobile-frame">
      <div style={{ padding: "12px 14px", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <div>
          <div style={{ fontWeight: 800, fontSize: 16 }}>{riderProfile?.name || "Delivery Rider"}</div>
          <div style={{ fontSize: 11, color: "var(--muted)" }}>
            {riderProfile?.vehicle ? `${riderProfile.vehicle.vehicle_type} • ${riderProfile.vehicle.plate_number}` : "No vehicle assigned"}
          </div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <button className="btn-danger" style={{ minHeight: 36, padding: "6px 10px", fontSize: 12 }} onClick={() => setSosOpen(true)}>
            <ShieldAlert size={14} /> SOS
          </button>
          <button className="btn-ghost" style={{ position: "relative", minHeight: 36, padding: 8 }} onClick={() => setNotifOpen(true)}>
            <Bell size={18} />
            {unreadCount > 0 && (
              <span style={{ position: "absolute", top: 3, right: 3, minWidth: 16, height: 16, borderRadius: 99, background: "var(--st-failed)", color: "#fff", fontSize: 10, fontWeight: 800, display: "grid", placeItems: "center", padding: "0 4px" }}>
                {unreadCount}
              </span>
            )}
          </button>
        </div>
      </div>

      <div style={{ padding: "0 16px", display: "flex", flexDirection: "column", gap: 12, flex: 1 }}>
        <LocationSharingPill active={onShift} />
        {queuedCount > 0 && <OfflineBanner queuedCount={queuedCount} />}
        {geofenceHint && (
          <div className="card" style={{ borderColor: "var(--secondary)", background: "var(--secondary-soft)", fontSize: 12, fontWeight: 600 }}>
            📍 {geofenceHint}
          </div>
        )}
        {sosSentAt && (
          <div className="card" style={{ background: "rgba(22,163,74,0.14)", borderColor: "var(--st-delivered)", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, padding: "10px 12px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, fontWeight: 600 }}>
              <CheckCircle2 size={16} color="var(--st-delivered)" />
              <span>SOS sent to Admin at {sosSentAt}</span>
            </div>
            <button className="btn-ghost" style={{ minHeight: 28, padding: 4 }} onClick={() => setSosSentAt(null)}><X size={14} /></button>
          </div>
        )}

        {tab === "home" && (
          <>
            <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              <div>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>Shift Status</div>
                <div style={{ fontSize: 20, fontWeight: 800, color: onShift ? "var(--secondary)" : "var(--muted)" }}>
                  {onShift ? "ONLINE" : "OFFLINE"}
                </div>
              </div>
              <button className={onShift ? "btn-danger" : "btn-teal"} onClick={toggleShift}>
                {onShift ? "Go Offline" : "Go Online"}
              </button>
            </div>

            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13, fontWeight: 700 }}>
                <span>COD Cash-in-Hand</span>
                <span className="tabular" style={{ color: codColor }}>₹{riderProfile?.current_cod || 0} / ₹{riderProfile?.cod_cap || 0}</span>
              </div>
              <div style={{ height: 10, borderRadius: 99, background: "var(--surface-alt)", marginTop: 8, overflow: "hidden" }}>
                <div style={{ width: `${codRatio * 100}%`, height: "100%", background: codColor, borderRadius: 99 }} />
              </div>
              {(riderProfile?.current_cod || 0) > 0 && (
                <button style={{ marginTop: 10, width: "100%", minHeight: 36, fontSize: 12 }} onClick={() => { setDepositAmt(String(riderProfile?.current_cod || 0)); setDepositOpen(true); }}>
                  Deposit Cash &amp; Reset COD Limit
                </button>
              )}
            </div>

            <div className="card">
              <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 6 }}>Assigned Orders ({orders.length})</div>
              {orders.length === 0 ? (
                <div style={{ color: "var(--muted)", fontSize: 13 }}>No orders assigned yet. Go online to receive dispatches.</div>
              ) : (
                orders.map((o) => (
                  <div key={o.id} className="card" style={{ marginTop: 8, cursor: "pointer" }} onClick={() => { setSelectedOrderId(o.id); setTab("active"); }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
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

        {tab === "active" && (
          activeOrder ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <MapView
                riders={
                  riderProfile?.last_lat != null && riderProfile?.last_lng != null
                    ? [
                        {
                          rider_id: riderProfile.id,
                          on_shift: riderProfile.on_shift,
                          status: riderProfile.status,
                          lat: riderProfile.last_lat,
                          lng: riderProfile.last_lng,
                          last_ping_at: riderProfile.last_ping_at,
                          age_seconds: 0,
                          stale_gps_alert: false,
                        },
                      ]
                    : []
                }
                focusOrder={activeOrder}
                routes={activeOrder.assigned_route ? [activeOrder.assigned_route as RouteOption] : []}
                selectedRouteId={activeOrder.assigned_route?.route_id || null}
                height={220}
              />
              {activeOrder.assigned_route && (
                <div className="chip" style={{ background: "var(--primary-soft)", color: "var(--primary)", fontSize: 11 }}>
                  Fastest route plotted • {activeOrder.assigned_route.distance_km} km • ~{activeOrder.assigned_route.eta_min} min • {activeOrder.assigned_route.traffic_label || activeOrder.assigned_route.source}
                </div>
              )}
              <div className="sheet">
                <div className="sheet-handle" />
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                  <div>
                    <div style={{ fontWeight: 800 }}>{activeOrder.external_ref}</div>
                    <div style={{ fontSize: 12, color: "var(--muted)" }}>{activeOrder.drop_address}</div>
                  </div>
                  <StatusChip status={activeOrder.status} pulse />
                </div>

                <div style={{ display: "flex", gap: 8, margin: "12px 0", flexWrap: "wrap" }}>
                  <a href={`https://maps.google.com/?q=${activeOrder.drop_lat},${activeOrder.drop_lng}`} target="_blank" rel="noreferrer" style={{ flex: "1 1 150px" }}>
                    <button style={{ width: "100%" }}><Navigation size={15} /> Open in Maps</button>
                  </a>
                  <button className="btn-danger" style={{ flex: "1 1 110px" }} onClick={() => advanceOrder(activeOrder, "FAILED", "Customer unavailable")}>
                    <AlertTriangle size={15} /> Failed
                  </button>
                </div>

                {activeOrder.status === "ARRIVED_DROP" && (
                  <div className="card" style={{ marginBottom: 10, display: "flex", flexDirection: "column", gap: 8 }}>
                    <div style={{ fontSize: 12, fontWeight: 700 }}>Proof of Delivery (OTP, Photo, or Signature)</div>
                    <input value={otpEntry} onChange={(e) => setOtpEntry(e.target.value)} placeholder="Customer OTP (6 digits)" className="tabular" />
                    <input type="file" accept="image/*" onChange={(e) => setPhotoFile(e.target.files?.[0] || null)} />
                    <div>
                      <div style={{ fontSize: 11, color: "var(--muted)", marginBottom: 4 }}>Signature pad:</div>
                      <canvas
                        ref={sigCanvasRef}
                        width={280}
                        height={90}
                        style={{ width: "100%", border: "1px dashed var(--border)", borderRadius: 8, background: "var(--surface-alt)", touchAction: "none" }}
                        onPointerDown={(e) => {
                          drawing.current = true;
                          const ctx = e.currentTarget.getContext("2d");
                          const r = e.currentTarget.getBoundingClientRect();
                          ctx?.beginPath();
                          ctx?.moveTo(((e.clientX - r.left) / r.width) * 280, ((e.clientY - r.top) / r.height) * 90);
                        }}
                        onPointerMove={(e) => {
                          if (!drawing.current) return;
                          const ctx = e.currentTarget.getContext("2d");
                          const r = e.currentTarget.getBoundingClientRect();
                          if (ctx) {
                            ctx.strokeStyle = "#3f51f5";
                            ctx.lineWidth = 2;
                            ctx.lineTo(((e.clientX - r.left) / r.width) * 280, ((e.clientY - r.top) / r.height) * 90);
                            ctx.stroke();
                            setHasSig(true);
                          }
                        }}
                        onPointerUp={() => { drawing.current = false; }}
                      />
                    </div>
                    {activeOrder.cod_amount > 0 && (
                      <label style={{ display: "flex", justifyContent: "space-between", fontWeight: 700, color: "var(--st-at-pickup)" }}>
                        <span>Collect COD ₹{activeOrder.cod_amount}</span>
                        <input type="checkbox" checked={codChecked} onChange={(e) => setCodChecked(e.target.checked)} style={{ width: 18, minHeight: 18 }} />
                      </label>
                    )}
                  </div>
                )}

                {NEXT_STEP[activeOrder.status] && (
                  <SwipeToConfirmButton
                    label={NEXT_STEP[activeOrder.status]!.label}
                    onConfirm={() => advanceOrder(activeOrder, NEXT_STEP[activeOrder.status]!.status)}
                  />
                )}
              </div>
            </div>
          ) : (
            <EmptyState title="No active delivery" subtitle="Assigned orders appear here as soon as admin dispatches them." />
          )
        )}

        {tab === "profile" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="card">
              <div style={{ fontWeight: 700 }}>Vehicle &amp; Compliance</div>
              <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>
                {riderProfile?.vehicle
                  ? `${riderProfile.vehicle.vehicle_type} • Max ${riderProfile.vehicle.capacity_kg} kg • Cold chain: ${riderProfile.vehicle.cold_chain ? "Yes" : "No"}`
                  : "Pending vehicle assignment"}
              </div>
              <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>
                Trust score: {riderProfile?.trust_score.toFixed(2) ?? "-"} • Shift limit: {riderProfile?.shift_hours_limit ?? 8}h
              </div>
            </div>
            <button style={{ width: "100%" }} onClick={() => setPrivacyOpen(true)}>Privacy Policy &amp; GPS Notice</button>
            <button className="btn-danger" onClick={() => setSosOpen(true)}><ShieldAlert size={16} /> Emergency SOS</button>
            <button style={{ width: "100%" }} onClick={onLogout}><LogOut size={16} /> Sign out</button>
          </div>
        )}
      </div>

      {incomingOffer && (
        <div className="modal-backdrop">
          <div className="card" style={{ width: "min(360px, 94vw)", borderColor: "var(--primary)", display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h3 style={{ margin: 0 }}>New Delivery Offer</h3>
              <span className="chip" style={{ background: offerSecsLeft <= 10 ? "rgba(220,38,38,0.15)" : "var(--primary-soft)", color: offerSecsLeft <= 10 ? "var(--st-failed)" : "var(--primary)", fontWeight: 800 }}>
                {offerSecsLeft}s
              </span>
            </div>
            <div style={{ fontSize: 13 }}>
              Order <strong>{incomingOffer.order_id.slice(0, 8)}</strong> • Attempt #{incomingOffer.attempt_number}
              {incomingOffer.eta_minutes ? ` • Est. ${incomingOffer.eta_minutes} min` : ""}
            </div>
            <input value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} placeholder="Decline reason (optional)" />
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn-danger" style={{ flex: 1 }} onClick={rejectIncomingOffer}>Decline</button>
              <button className="btn-teal" style={{ flex: 1 }} onClick={acceptIncomingOffer}>Accept</button>
            </div>
          </div>
        </div>
      )}

      {depositOpen && (
        <div className="modal-backdrop">
          <div className="card" style={{ width: "min(360px, 94vw)", display: "flex", flexDirection: "column", gap: 10 }}>
            <h3 style={{ margin: 0 }}>Deposit COD Cash</h3>
            <input type="number" value={depositAmt} onChange={(e) => setDepositAmt(e.target.value)} placeholder="Amount (₹)" />
            <input value={depositNote} onChange={(e) => setDepositNote(e.target.value)} placeholder="Reference / receipt note" />
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
              <button onClick={() => setDepositOpen(false)}>Cancel</button>
              <button className="btn-teal" onClick={submitCodDeposit}>Submit Deposit</button>
            </div>
          </div>
        </div>
      )}

      {sosOpen && (
        <div className="modal-backdrop">
          <div className="card" style={{ width: "min(360px, 94vw)" }}>
            <h3 style={{ marginTop: 0, color: "var(--st-failed)" }}>Trigger Emergency SOS?</h3>
            <textarea rows={2} value={sosMsg} onChange={(e) => setSosMsg(e.target.value)} style={{ marginBottom: 12 }} />
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
              <button onClick={() => setSosOpen(false)} disabled={sosSending}>Cancel</button>
              <button className="btn-danger" onClick={confirmSendSos} disabled={sosSending}>{sosSending ? "Sending..." : "Share SOS Now"}</button>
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
            notifications.map((n) => (
              <div key={n.id} className="card" style={{ padding: 12, marginBottom: 8 }}>
                <div style={{ fontWeight: 700, fontSize: 13 }}>{n.event_type === "rider.sos" ? "🚨 SOS Alert Sent" : n.event_type}</div>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>{n.payload?.message}</div>
              </div>
            ))
          )}
        </div>
      )}

      {gpsConsentOpen && (
        <div className="modal-backdrop">
          <div className="card" style={{ width: "min(380px, 94vw)", display: "flex", flexDirection: "column", gap: 10 }}>
            <h3 style={{ margin: 0 }}>Allow Location Sharing?</h3>
            <div style={{ fontSize: 13, lineHeight: 1.5, color: "var(--muted)" }}>
              Going <strong>ONLINE</strong> shares your live GPS coordinates with your dispatcher (and with a customer only while you are actively delivering their order). Tracking stops immediately when you go <strong>OFFLINE</strong>.
            </div>
            <button className="btn-ghost" style={{ justifyContent: "flex-start", padding: 0, minHeight: 28, fontSize: 12, color: "var(--primary)" }} onClick={() => setPrivacyOpen(true)}>
              Read Privacy Policy &amp; GPS Notice
            </button>
            <div style={{ display: "flex", gap: 8 }}>
              <button style={{ flex: 1 }} onClick={() => setGpsConsentOpen(false)}>Not Now</button>
              <button className="btn-teal" style={{ flex: 1 }} onClick={acceptGpsConsentAndGoOnline}>I Agree &amp; Go Online</button>
            </div>
          </div>
        </div>
      )}

      <PrivacyModal open={privacyOpen} onClose={() => setPrivacyOpen(false)} />

      <nav className="mobile-nav" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
        <button className={tab === "home" ? "active" : ""} onClick={() => setTab("home")}><Home size={18} />Home</button>
        <button className={tab === "active" ? "active" : ""} onClick={() => setTab("active")}><ListChecks size={18} />Active</button>
        <button className={tab === "profile" ? "active" : ""} onClick={() => setTab("profile")}><User size={18} />Profile</button>
      </nav>
    </div>
  );
}
