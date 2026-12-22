import { useState } from "react";
import { AlertTriangle, BatteryCharging, Bell, CheckCircle2, Home, ListChecks, LogOut, Navigation, ShieldAlert, User, Wallet, X } from "lucide-react";
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis } from "recharts";
import { AppNotification, OrderItem, OrderStatus, RiderInfo } from "../data/types";
import { CountdownRing, LocationSharingPill, OfflineBanner, StatusChip, SwipeToConfirmButton } from "../ui/components";
import { MapView } from "../ui/MapView";

interface Props {
  rider: RiderInfo;
  orders: OrderItem[];
  notifications: AppNotification[];
  onToggleShift: (onShift: boolean) => void;
  onAdvanceOrder: (orderId: string, next: OrderStatus, note?: string) => void;
  onSendSos: (message: string, lat: number, lng: number) => Promise<boolean>;
  onMarkAllRead: () => void;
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

const EARNINGS_DATA = [
  { day: "Mon", amt: 1120 },
  { day: "Tue", amt: 1380 },
  { day: "Wed", amt: 980 },
  { day: "Thu", amt: 1640 },
  { day: "Fri", amt: 1890 },
  { day: "Sat", amt: 2150 },
  { day: "Sun", amt: 1480 },
];

export function RiderApp({ rider, orders, notifications, onToggleShift, onAdvanceOrder, onSendSos, onMarkAllRead, onLogout }: Props) {
  const [tab, setTab] = useState<"home" | "active" | "earnings" | "profile">("home");
  const [incoming, setIncoming] = useState<OrderItem | null>(null);
  const [offlineSim, setOfflineSim] = useState(false);
  const [otpEntry, setOtpEntry] = useState("");
  const [codChecked, setCodChecked] = useState(false);
  const [sosOpen, setSosOpen] = useState(false);
  const [sosMsg, setSosMsg] = useState("Emergency — need immediate assistance");
  const [sosSending, setSosSending] = useState(false);
  const [sosSentAt, setSosSentAt] = useState<string | null>(null);
  const [notifOpen, setNotifOpen] = useState(false);

  const unreadCount = notifications.filter((n) => n.status !== "read").length;

  async function confirmSendSos() {
    setSosSending(true);
    let lat = rider.lat;
    let lng = rider.lng;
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

  const myOrders = orders.filter((o) => o.assignedRiderId === rider.id);
  const activeOrder = myOrders.find((o) => !["DELIVERED", "FAILED", "CANCELLED"].includes(o.status));
  const codRatio = Math.min(1, rider.codHeld / Math.max(1, rider.codCap));
  const codColor = codRatio >= 0.85 ? "var(--st-failed)" : codRatio >= 0.6 ? "var(--st-at-pickup)" : "var(--secondary)";

  return (
    <div className="mobile-frame">
      <div style={{ padding: "12px 14px", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontWeight: 800, fontSize: 16 }}>{rider.name}</div>
          <div style={{ fontSize: 11, color: "var(--muted)" }}>{rider.vehicleIcon} {rider.vehicleType} • {rider.plate}</div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          <button
            className="btn-danger"
            style={{ minHeight: 36, padding: "6px 10px", fontSize: 12 }}
            onClick={() => setSosOpen(true)}
            aria-label="Emergency SOS"
          >
            <ShieldAlert size={14} /> SOS
          </button>
          <button
            className="btn-ghost"
            style={{ position: "relative", minHeight: 36, padding: 8 }}
            onClick={() => setNotifOpen(true)}
            aria-label="Notifications"
          >
            <Bell size={18} />
            {unreadCount > 0 && (
              <span
                style={{
                  position: "absolute",
                  top: 3,
                  right: 3,
                  minWidth: 16,
                  height: 16,
                  borderRadius: 99,
                  background: "var(--st-failed)",
                  color: "#fff",
                  fontSize: 10,
                  fontWeight: 800,
                  display: "grid",
                  placeItems: "center",
                  padding: "0 4px",
                }}
              >
                {unreadCount}
              </span>
            )}
          </button>
        </div>
      </div>

      <div style={{ padding: "0 16px", display: "flex", flexDirection: "column", gap: 12, flex: 1 }}>
        <LocationSharingPill active={rider.onShift} />
        {sosSentAt && (
          <div
            className="card"
            style={{
              background: "rgba(22,163,74,0.14)",
              borderColor: "var(--st-delivered)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              padding: "10px 12px",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, fontWeight: 600 }}>
              <CheckCircle2 size={16} color="var(--st-delivered)" />
              <span>SOS sent to Admin at {sosSentAt}</span>
            </div>
            <button className="btn-ghost" style={{ minHeight: 28, padding: 4 }} onClick={() => setSosSentAt(null)}>
              <X size={14} />
            </button>
          </div>
        )}
        {offlineSim && <OfflineBanner queuedCount={2} />}

        {tab === "home" && (
          <>
            <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              <div>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>Shift Status</div>
                <div style={{ fontSize: 20, fontWeight: 800, color: rider.onShift ? "var(--secondary)" : "var(--muted)" }}>
                  {rider.onShift ? "ONLINE" : "OFFLINE"}
                </div>
                <div className="tabular" style={{ fontSize: 11, color: "var(--muted)" }}>
                  {rider.onShift ? `Remaining: ${rider.shiftHoursLeft.toFixed(1)} hrs` : "Go online to receive orders"}
                </div>
              </div>
              <button
                className={rider.onShift ? "btn-danger" : "btn-teal"}
                style={{ minWidth: 108, flexShrink: 0 }}
                onClick={() => onToggleShift(!rider.onShift)}
              >
                {rider.onShift ? "Go Offline" : "Go Online"}
              </button>
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 8 }}>
              <div className="card" style={{ padding: 10 }}>
                <div style={{ fontSize: 11, color: "var(--muted)" }}>Trips</div>
                <div className="tabular" style={{ fontSize: 18, fontWeight: 800 }}>{rider.deliveriesToday}</div>
              </div>
              <div className="card" style={{ padding: 10 }}>
                <div style={{ fontSize: 11, color: "var(--muted)" }}>Earnings</div>
                <div className="tabular" style={{ fontSize: 18, fontWeight: 800 }}>₹{rider.earningsToday}</div>
              </div>
              <div className="card" style={{ padding: 10 }}>
                <div style={{ fontSize: 11, color: "var(--muted)" }}>Rating</div>
                <div className="tabular" style={{ fontSize: 18, fontWeight: 800 }}>★ {rider.rating}</div>
              </div>
            </div>

            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13, fontWeight: 700 }}>
                <span>COD Cash-in-Hand</span>
                <span className="tabular" style={{ color: codColor }}>₹{rider.codHeld} / ₹{rider.codCap}</span>
              </div>
              <div style={{ height: 10, borderRadius: 99, background: "var(--surface-alt)", marginTop: 8, overflow: "hidden" }}>
                <div style={{ width: `${codRatio * 100}%`, height: "100%", background: codColor, borderRadius: 99 }} />
              </div>
              {codRatio >= 0.8 && (
                <div style={{ fontSize: 11, color: "var(--st-failed)", marginTop: 6, fontWeight: 600 }}>
                  Near COD cap — deposit cash to continue receiving COD orders.
                </div>
              )}
            </div>

            <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
                <BatteryCharging color="var(--secondary)" />
                <div>
                  <div style={{ fontWeight: 700, fontSize: 13 }}>EV Battery • {rider.batteryPct}%</div>
                  <div className="tabular" style={{ fontSize: 11, color: "var(--muted)" }}>Est. range {rider.rangeKm} km</div>
                </div>
              </div>
              <button style={{ minHeight: 36, fontSize: 12, padding: "6px 10px" }} onClick={() => setOfflineSim((s) => !s)}>
                {offlineSim ? "Go Online Net" : "Simulate Offline"}
              </button>
            </div>

            <MapView riders={[rider]} orders={orders} height={180} />

            <button
              className="btn-primary"
              onClick={() => {
                const candidate = orders.find((o) => o.status === "CREATED") || orders[0];
                setIncoming(candidate);
              }}
            >
              Preview Incoming Order Alert
            </button>
          </>
        )}

        {tab === "active" && (
          activeOrder ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <MapView riders={[rider]} focusOrder={activeOrder} height={210} />
              <div className="sheet">
                <div className="sheet-handle" />
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <div>
                    <div style={{ fontWeight: 800 }}>{activeOrder.ref}</div>
                    <div style={{ fontSize: 12, color: "var(--muted)" }}>{activeOrder.drop}</div>
                  </div>
                  <StatusChip status={activeOrder.status} pulse />
                </div>

                <div style={{ display: "flex", gap: 8, margin: "12px 0", flexWrap: "wrap" }}>
                  <a
                    href={`https://maps.google.com/?q=${activeOrder.dropLat},${activeOrder.dropLng}`}
                    target="_blank"
                    rel="noreferrer"
                    style={{ flex: "1 1 150px" }}
                  >
                    <button style={{ width: "100%" }}><Navigation size={15} /> Open in Maps</button>
                  </a>
                  <button
                    className="btn-danger"
                    style={{ flex: "1 1 110px" }}
                    onClick={() => onAdvanceOrder(activeOrder.id, "FAILED", "Customer unavailable")}
                  >
                    <AlertTriangle size={15} /> Failed
                  </button>
                </div>

                {(activeOrder.fragile || activeOrder.tempControl) && (
                  <div className="chip" style={{ width: "100%", justifyContent: "center", marginBottom: 10, background: "rgba(217,119,6,0.14)", color: "var(--st-at-pickup)" }}>
                    {activeOrder.fragile ? "Fragile handling required" : ""} {activeOrder.tempControl ? "• Maintain cold storage" : ""}
                  </div>
                )}

                {activeOrder.status === "ARRIVED_DROP" && (
                  <div className="card" style={{ marginBottom: 10, display: "flex", flexDirection: "column", gap: 8 }}>
                    <input value={otpEntry} onChange={(e) => setOtpEntry(e.target.value)} placeholder="Customer OTP (6 digits)" className="tabular" />
                    {activeOrder.codAmount > 0 && (
                      <label style={{ display: "flex", justifyContent: "space-between", fontWeight: 700, color: "var(--st-at-pickup)" }}>
                        <span>Collect COD ₹{activeOrder.codAmount}</span>
                        <input type="checkbox" checked={codChecked} onChange={(e) => setCodChecked(e.target.checked)} style={{ width: 18, minHeight: 18 }} />
                      </label>
                    )}
                  </div>
                )}

                {NEXT_STEP[activeOrder.status] && (
                  <SwipeToConfirmButton
                    label={NEXT_STEP[activeOrder.status]!.label}
                    onConfirm={() => onAdvanceOrder(activeOrder.id, NEXT_STEP[activeOrder.status]!.status)}
                  />
                )}
              </div>
            </div>
          ) : (
            <div className="card" style={{ textAlign: "center", padding: 32 }}>
              <div style={{ fontSize: 32 }}>🛵</div>
              <h3>No active delivery</h3>
              <p style={{ color: "var(--muted)", fontSize: 13 }}>Stay online — new AI-matched deliveries appear here automatically.</p>
            </div>
          )
        )}

        {tab === "earnings" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="card">
              <div style={{ fontSize: 12, color: "var(--muted)" }}>This Week</div>
              <div className="tabular" style={{ fontSize: 28, fontWeight: 800 }}>₹10,640</div>
              <div style={{ height: 180, marginTop: 12 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={EARNINGS_DATA}>
                    <XAxis dataKey="day" stroke="var(--muted)" fontSize={11} />
                    <Tooltip />
                    <Bar dataKey="amt" fill="#3f51f5" radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        )}

        {tab === "profile" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="card">
              <div style={{ fontWeight: 700 }}>Vehicle &amp; Equipment</div>
              <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>
                {rider.vehicleType} • Max {rider.capacityKg} kg • Cold chain: {rider.coldChain ? "Yes" : "No"} • Closed box: {rider.closedBox ? "Yes" : "No"}
              </div>
            </div>
            <div className="card">
              <div style={{ fontWeight: 700 }}>Compliance</div>
              <div style={{ fontSize: 12, color: "var(--secondary)", marginTop: 4 }}>Documents verified • Completion {rider.completionRate}%</div>
            </div>
            <button className="btn-danger" onClick={() => setSosOpen(true)}>
              <ShieldAlert size={16} /> Emergency SOS
            </button>
            <button style={{ width: "100%" }} onClick={onLogout}>
              <LogOut size={16} /> Sign out
            </button>
          </div>
        )}
      </div>

      {/* Incoming Order Takeover */}
      {incoming && (
        <div className="modal-backdrop">
          <div className="card fade-slide" style={{ width: "min(390px, 94vw)", textAlign: "center", padding: 24 }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: "var(--primary)", marginBottom: 8 }}>NEW ORDER MATCH</div>
            <div style={{ display: "flex", justifyContent: "center", marginBottom: 12 }}>
              <CountdownRing seconds={30} onExpire={() => setIncoming(null)} />
            </div>
            <div className="tabular" style={{ fontSize: 22, fontWeight: 800 }}>₹{incoming.priceInr} payout • {incoming.distanceKm} km</div>
            <div style={{ fontSize: 13, color: "var(--muted)", margin: "8px 0 14px" }}>
              {incoming.pickup} → {incoming.drop}
            </div>
            <div style={{ display: "flex", gap: 6, justifyContent: "center", marginBottom: 14, flexWrap: "wrap" }}>
              <span className="chip" style={{ background: "var(--surface-alt)" }}>{incoming.weightKg} kg</span>
              {incoming.fragile && <span className="chip" style={{ background: "rgba(217,119,6,0.15)", color: "var(--st-at-pickup)" }}>Fragile</span>}
              {incoming.tempControl && <span className="chip" style={{ background: "rgba(13,148,136,0.15)", color: "var(--secondary)" }}>Cold</span>}
              {incoming.codAmount > 0 && <span className="chip" style={{ background: "rgba(234,88,12,0.15)", color: "var(--st-picked-up)" }}>COD ₹{incoming.codAmount}</span>}
            </div>
            <SwipeToConfirmButton
              label="Swipe to Accept"
              onConfirm={() => {
                onAdvanceOrder(incoming.id, "ACCEPTED", "Accepted by rider");
                setIncoming(null);
                setTab("active");
              }}
            />
            <button className="btn-ghost" style={{ marginTop: 8, width: "100%" }} onClick={() => setIncoming(null)}>
              Reject order
            </button>
          </div>
        </div>
      )}

      {sosOpen && (
        <div className="modal-backdrop">
          <div className="card" style={{ width: "min(360px, 94vw)" }}>
            <h3 style={{ marginTop: 0, color: "var(--st-failed)", display: "flex", alignItems: "center", gap: 8 }}>
              <ShieldAlert size={20} /> Trigger Emergency SOS?
            </h3>
            <p style={{ fontSize: 13, color: "var(--muted)", marginTop: 0 }}>
              This sends a critical alert with your live GPS coordinates to the Admin &amp; dispatcher team immediately.
            </p>
            <textarea
              rows={2}
              value={sosMsg}
              onChange={(e) => setSosMsg(e.target.value)}
              placeholder="Optional note (e.g. accident, flat tire, unsafe area)"
              style={{ marginBottom: 12 }}
            />
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", flexWrap: "wrap" }}>
              <button onClick={() => setSosOpen(false)} disabled={sosSending}>Cancel</button>
              <button className="btn-danger" onClick={confirmSendSos} disabled={sosSending}>
                {sosSending ? "Sending SOS..." : "Share SOS Now"}
              </button>
            </div>
          </div>
        </div>
      )}

      {notifOpen && (
        <div className="drawer fade-slide" style={{ width: "min(380px, 100vw)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <h3 style={{ margin: 0 }}>Notifications</h3>
            <div style={{ display: "flex", gap: 6 }}>
              {unreadCount > 0 && (
                <button style={{ minHeight: 32, padding: "4px 8px", fontSize: 11 }} onClick={onMarkAllRead}>Mark all read</button>
              )}
              <button className="btn-ghost" style={{ minHeight: 32, padding: 6 }} onClick={() => setNotifOpen(false)}><X size={18} /></button>
            </div>
          </div>
          {notifications.length === 0 ? (
            <div className="card" style={{ color: "var(--muted)", fontSize: 13 }}>No notifications yet.</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {notifications.map((n) => (
                <div
                  key={n.id}
                  className="card"
                  style={{
                    padding: 12,
                    borderColor: n.event_type === "rider.sos" ? "var(--st-failed)" : n.status !== "read" ? "var(--primary)" : "var(--border)",
                  }}
                >
                  <div style={{ fontWeight: 700, fontSize: 13 }}>{n.event_type === "rider.sos" ? "🚨 SOS Alert Sent" : n.event_type}</div>
                  <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>{n.payload?.message || "Status update"}</div>
                  <div className="tabular" style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>{new Date(n.created_at).toLocaleString()}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <nav className="mobile-nav" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
        <button className={tab === "home" ? "active" : ""} onClick={() => setTab("home")}><Home size={18} />Home</button>
        <button className={tab === "active" ? "active" : ""} onClick={() => setTab("active")}><ListChecks size={18} />Orders</button>
        <button className={tab === "earnings" ? "active" : ""} onClick={() => setTab("earnings")}><Wallet size={18} />Earnings</button>
        <button className={tab === "profile" ? "active" : ""} onClick={() => setTab("profile")}><User size={18} />Profile</button>
      </nav>
    </div>
  );
}
