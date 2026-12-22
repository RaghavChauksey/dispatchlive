import { useState } from "react";
import { Bell, CheckCircle2, CloudRain, Copy, Home, LogOut, MapPin, MessageSquare, Package, Phone, Repeat, ShieldCheck, User, X } from "lucide-react";
import { buildVehicleOptions, SAVED_ADDRESSES } from "../data/mockData";
import { AppNotification, OrderItem, RiderInfo } from "../data/types";
import { AvatarWithPresenceDot, EmptyState, OrderTimeline, RatingStars, StatusChip } from "../ui/components";
import { MapView } from "../ui/MapView";

interface Props {
  userName?: string;
  userEmail?: string;
  orders: OrderItem[];
  riders: RiderInfo[];
  notifications: AppNotification[];
  dark: boolean;
  onToggleTheme: () => void;
  onMarkAllRead: () => void;
  onLogout: () => void;
  onCreateOrder: (o: OrderItem) => void;
}

type Tab = "home" | "create" | "track" | "orders" | "profile";

export function CustomerApp({ userName = "Ananya Deshmukh", userEmail = "+91 99001 44512", orders, riders, notifications, dark, onToggleTheme, onMarkAllRead, onLogout, onCreateOrder }: Props) {
  const [notifOpen, setNotifOpen] = useState(false);
  const unreadCount = notifications.filter((n) => n.status !== "read").length;
  const [onboarded, setOnboarded] = useState(true);
  const [introIdx, setIntroIdx] = useState(0);
  const [otpDigits, setOtpDigits] = useState(["4", "8", "2", "9", "1", "0"]);
  const [tab, setTab] = useState<Tab>("home");
  const [orderTab, setOrderTab] = useState<"active" | "completed" | "cancelled">("active");
  const [selectedOrder, setSelectedOrder] = useState<OrderItem | null>(orders[0] || null);
  const [rating, setRating] = useState(5);
  const [tip, setTip] = useState(20);

  // 3-step create order state
  const [step, setStep] = useState<1 | 2 | 3 | 4>(1);
  const [pickup, setPickup] = useState(SAVED_ADDRESSES[0].address);
  const [drop, setDrop] = useState(SAVED_ADDRESSES[1].address);
  const [category, setCategory] = useState("Parcel");
  const [weight, setWeight] = useState(4);
  const [size, setSize] = useState<"S" | "M" | "L" | "XL" | "Bulky">("M");
  const [fragile, setFragile] = useState(false);
  const [cold, setCold] = useState(false);
  const [weatherSensitive, setWeatherSensitive] = useState(true);
  const [urgency, setUrgency] = useState<"instant" | "express" | "same_day" | "standard">("instant");
  const [cod, setCod] = useState(0);
  const [chosenVehicle, setChosenVehicle] = useState("ev_scooter");
  const [createdRef, setCreatedRef] = useState<string | null>(null);

  const activeOrder = orders.find((o) => !["DELIVERED", "FAILED", "CANCELLED"].includes(o.status));
  const tracked = selectedOrder || activeOrder || orders[0];
  const assignedRider = tracked?.assignedRiderId ? riders.find((r) => r.id === tracked.assignedRiderId) : undefined;
  const vehicleOptions = buildVehicleOptions(weight, cold, fragile);
  const pickedVehicle = vehicleOptions.find((v) => v.id === chosenVehicle && v.eligible) || vehicleOptions.find((v) => v.eligible)!;

  if (!onboarded) {
    const slides = [
      { icon: "📍", title: "Track every turn live", text: "See your rider glide along the route with traffic-aware ETA and OTP security." },
      { icon: "🛵", title: "Pick the right vehicle", text: "From hyperlocal walkers to reefer vans — matched to weight, cold chain, and rain." },
      { icon: "🛡️", title: "Verified safe delivery", text: "Every handoff is protected with OTP, photo proof, and full audit history." },
    ];
    return (
      <div className="mobile-frame" style={{ padding: 20, justifyContent: "center" }}>
        <div className="card fade-slide" style={{ textAlign: "center", padding: 28 }}>
          <div style={{ fontSize: 52, marginBottom: 12 }}>{slides[introIdx].icon}</div>
          <h2 style={{ margin: "0 0 8px" }}>{slides[introIdx].title}</h2>
          <p style={{ color: "var(--muted)", fontSize: 14, lineHeight: 1.5 }}>{slides[introIdx].text}</p>
          <div style={{ display: "flex", justifyContent: "center", gap: 6, margin: "16px 0" }}>
            {slides.map((_, i) => (
              <span
                key={i}
                onClick={() => setIntroIdx(i)}
                style={{
                  width: i === introIdx ? 22 : 8,
                  height: 8,
                  borderRadius: 99,
                  background: i === introIdx ? "var(--primary)" : "var(--border)",
                  cursor: "pointer",
                }}
              />
            ))}
          </div>
          <div style={{ textAlign: "left", marginTop: 18 }}>
            <label style={{ fontSize: 12, color: "var(--muted)", fontWeight: 600 }}>Enter 6-digit OTP (+91 98450 •••••)</label>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(6, 1fr)", gap: 8, marginTop: 8 }}>
              {otpDigits.map((d, idx) => (
                <input
                  key={idx}
                  maxLength={1}
                  value={d}
                  onChange={(e) => {
                    const next = [...otpDigits];
                    next[idx] = e.target.value;
                    setOtpDigits(next);
                  }}
                  className="tabular"
                  style={{ textAlign: "center", fontWeight: 800, fontSize: 18, padding: 8 }}
                />
              ))}
            </div>
          </div>
          <button className="btn-primary" style={{ width: "100%", marginTop: 18 }} onClick={() => setOnboarded(true)}>
            Verify &amp; Continue
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="mobile-frame">
      {/* Top Bar */}
      <div style={{ padding: "14px 16px", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <div>
          <div style={{ fontSize: 12, color: "var(--muted)" }}>Hi {userName.split(" ")[0]} 👋</div>
          <div style={{ display: "flex", alignItems: "center", gap: 4, fontWeight: 700, fontSize: 14 }}>
            <MapPin size={14} color="var(--primary)" /> Indiranagar, Bengaluru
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
        {tab === "home" && (
          <>
            <div className="card" style={{ background: "linear-gradient(135deg, #3f51f5 0%, #5b6cf9 100%)", color: "#fff", border: "none" }}>
              <div style={{ fontSize: 18, fontWeight: 800 }}>Send a package</div>
              <div style={{ fontSize: 13, opacity: 0.9, margin: "4px 0 14px" }}>Fastest pickup in ~6 mins • Live GPS tracking</div>
              <button
                style={{ width: "100%", background: "#fff", color: "#3f51f5", border: "none" }}
                onClick={() => {
                  setStep(1);
                  setTab("create");
                }}
              >
                Book Delivery Now
              </button>
            </div>

            {activeOrder && (
              <div
                className="card card-hover"
                style={{ cursor: "pointer" }}
                onClick={() => {
                  setSelectedOrder(activeOrder);
                  setTab("track");
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <StatusChip status={activeOrder.status} pulse />
                  <span className="tabular" style={{ fontSize: 13, fontWeight: 700, color: "var(--secondary)" }}>
                    ETA {activeOrder.etaMinutes} min
                  </span>
                </div>
                <div style={{ fontWeight: 700, marginTop: 8 }}>{activeOrder.ref} • {activeOrder.category}</div>
                <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 2 }}>{activeOrder.drop}</div>
                <div style={{ height: 5, background: "var(--surface-alt)", borderRadius: 99, marginTop: 10, overflow: "hidden" }}>
                  <div style={{ width: "70%", height: "100%", background: "var(--primary)", borderRadius: 99 }} />
                </div>
              </div>
            )}

            <div>
              <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 8 }}>Quick categories</div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 8 }}>
                {[
                  ["🍔", "Food"],
                  ["🛒", "Groceries"],
                  ["📦", "Parcel"],
                  ["📄", "Documents"],
                  ["🛋️", "Furniture"],
                  ["💊", "Medicine"],
                ].map(([icon, label]) => (
                  <button
                    key={label}
                    style={{ flexDirection: "column", padding: "12px 6px", background: "var(--surface)" }}
                    onClick={() => {
                      setCategory(label);
                      setStep(1);
                      setTab("create");
                    }}
                  >
                    <span style={{ fontSize: 22 }}>{icon}</span>
                    <span style={{ fontSize: 12 }}>{label}</span>
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 8 }}>Recent orders</div>
              {orders.slice(0, 2).map((o) => (
                <div key={o.id} className="card" style={{ marginBottom: 8, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <div style={{ flex: 1, minWidth: 140 }}>
                    <div style={{ fontWeight: 700, fontSize: 13 }}>{o.ref} • {o.category}</div>
                    <div style={{ fontSize: 11, color: "var(--muted)", overflowWrap: "anywhere" }}>{o.drop}</div>
                  </div>
                  <button style={{ padding: "6px 10px", minHeight: 36, fontSize: 12, flexShrink: 0 }} onClick={() => { setDrop(o.drop); setStep(2); setTab("create"); }}>
                    <Repeat size={13} /> Repeat
                  </button>
                </div>
              ))}
            </div>
          </>
        )}

        {tab === "create" && (
          <div className="fade-slide" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ display: "flex", gap: 6 }}>
              {[1, 2, 3].map((n) => (
                <div key={n} style={{ flex: 1, height: 5, borderRadius: 99, background: step >= n ? "var(--primary)" : "var(--border)" }} />
              ))}
            </div>

            {step === 1 && (
              <>
                <h3 style={{ margin: 0 }}>Step 1 • Route</h3>
                <MapView riders={riders.filter((r) => r.onShift)} height={180} />
                <input value={pickup} onChange={(e) => setPickup(e.target.value)} placeholder="Pickup address" />
                <div style={{ display: "flex", justifyContent: "flex-end" }}>
                  <button style={{ minHeight: 32, padding: "4px 10px", fontSize: 12 }} onClick={() => { const t = pickup; setPickup(drop); setDrop(t); }}>
                    ⇅ Swap
                  </button>
                </div>
                <input value={drop} onChange={(e) => setDrop(e.target.value)} placeholder="Drop address" />
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {SAVED_ADDRESSES.map((a) => (
                    <button key={a.label} style={{ minHeight: 32, padding: "4px 10px", fontSize: 12 }} onClick={() => setDrop(a.address)}>
                      {a.label}
                    </button>
                  ))}
                </div>
                <button className="btn-primary" onClick={() => setStep(2)}>Next: Package details</button>
              </>
            )}

            {step === 2 && (
              <>
                <h3 style={{ margin: 0 }}>Step 2 • Package</h3>
                <label style={{ fontSize: 12, color: "var(--muted)" }}>Weight: <strong className="tabular">{weight} kg</strong></label>
                <input type="range" min={1} max={120} value={weight} onChange={(e) => setWeight(Number(e.target.value))} style={{ padding: 0, minHeight: 28 }} />
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {(["S", "M", "L", "XL", "Bulky"] as const).map((sz) => (
                    <button key={sz} className={size === sz ? "btn-primary" : undefined} style={{ flex: "1 1 56px", padding: "6px 4px", fontSize: 12 }} onClick={() => setSize(sz)}>
                      {sz}
                    </button>
                  ))}
                </div>
                <div className="card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  <label style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                    <span>Fragile handling</span>
                    <input type="checkbox" checked={fragile} onChange={(e) => setFragile(e.target.checked)} style={{ width: 18, minHeight: 18 }} />
                  </label>
                  <label style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                    <span>Keep cold (insulated / reefer)</span>
                    <input type="checkbox" checked={cold} onChange={(e) => setCold(e.target.checked)} style={{ width: 18, minHeight: 18 }} />
                  </label>
                  <label style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                    <span>Weather-sensitive</span>
                    <input type="checkbox" checked={weatherSensitive} onChange={(e) => setWeatherSensitive(e.target.checked)} style={{ width: 18, minHeight: 18 }} />
                  </label>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                  {(["instant", "express", "same_day", "standard"] as const).map((u) => (
                    <button key={u} className={urgency === u ? "btn-primary" : undefined} onClick={() => setUrgency(u)} style={{ fontSize: 12, textTransform: "capitalize" }}>
                      {u.replace("_", " ")}
                    </button>
                  ))}
                </div>
                <input type="number" min={0} value={cod} onChange={(e) => setCod(Number(e.target.value))} placeholder="COD Amount (₹)" />
                <div style={{ display: "flex", gap: 8 }}>
                  <button onClick={() => setStep(1)}>Back</button>
                  <button className="btn-primary" style={{ flex: 1 }} onClick={() => setStep(3)}>Choose vehicle</button>
                </div>
              </>
            )}

            {step === 3 && (
              <>
                <h3 style={{ margin: 0 }}>Step 3 • Choose delivery</h3>
                <div className="chip" style={{ background: "rgba(234,88,12,0.14)", color: "var(--st-picked-up)" }}>
                  <CloudRain size={14} /> Heavy traffic &amp; light rain: EV Scooter is 12 min faster
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {vehicleOptions.map((v) => (
                    <button
                      key={v.id}
                      disabled={!v.eligible}
                      onClick={() => setChosenVehicle(v.id)}
                      className="card"
                      style={{
                        width: "100%",
                        justifyContent: "space-between",
                        gap: 8,
                        padding: 12,
                        borderColor: chosenVehicle === v.id && v.eligible ? "var(--primary)" : "var(--border)",
                        background: chosenVehicle === v.id && v.eligible ? "var(--primary-soft)" : "var(--surface)",
                      }}
                    >
                      <div style={{ display: "flex", gap: 8, alignItems: "center", textAlign: "left", flex: 1, minWidth: 0 }}>
                        <span style={{ fontSize: 24, flexShrink: 0 }}>{v.icon}</span>
                        <div style={{ minWidth: 0 }}>
                          <div style={{ fontWeight: 700, fontSize: 13, display: "flex", flexWrap: "wrap", alignItems: "center", gap: 4 }}>
                            <span>{v.name}</span>
                            {v.tag && v.eligible && <span className="chip" style={{ background: "var(--secondary-soft)", color: "var(--secondary)", padding: "2px 6px", fontSize: 10 }}>{v.tag}</span>}
                          </div>
                          <div style={{ fontSize: 11, color: "var(--muted)" }}>
                            {v.eligible ? `Max ${v.capacityKg} kg • ~${v.etaMin} min` : v.disabledReason}
                          </div>
                        </div>
                      </div>
                      <span className="tabular" style={{ fontWeight: 800, flexShrink: 0 }}>₹{v.priceInr}</span>
                    </button>
                  ))}
                </div>
                <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <div>
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>Total ({pickedVehicle.name})</div>
                    <div className="tabular" style={{ fontSize: 20, fontWeight: 800 }}>₹{pickedVehicle.priceInr}</div>
                  </div>
                  <button
                    className="btn-teal"
                    onClick={() => {
                      const ref = `DL-${Math.floor(5000 + Math.random() * 4000)}`;
                      const newOrder: OrderItem = {
                        id: `o-${Date.now()}`,
                        ref,
                        customerName: "Ananya Deshmukh",
                        customerPhone: "+91 99001 44512",
                        pickup,
                        pickupLat: 12.9784,
                        pickupLng: 77.6408,
                        drop,
                        dropLat: 12.9665,
                        dropLng: 77.6033,
                        status: "CREATED",
                        category,
                        weightKg: weight,
                        size,
                        fragile,
                        tempControl: cold,
                        weatherSensitive,
                        urgency,
                        priceInr: pickedVehicle.priceInr,
                        codAmount: cod,
                        codCollected: false,
                        otp: String(Math.floor(100000 + Math.random() * 899999)),
                        assignedRiderId: null,
                        assignedRiderName: null,
                        etaMinutes: pickedVehicle.etaMin,
                        lateAlert: false,
                        distanceKm: 5.1,
                        createdAt: "Just now",
                        timeline: [{ status: "CREATED", label: "Order placed — awaiting AI/manual dispatch", timestamp: "Now" }],
                      };
                      onCreateOrder(newOrder);
                      setSelectedOrder(newOrder);
                      setCreatedRef(ref);
                      setStep(4);
                    }}
                  >
                    Confirm order
                  </button>
                </div>
              </>
            )}

            {step === 4 && (
              <div className="card fade-slide" style={{ textAlign: "center", padding: 28 }}>
                <CheckCircle2 size={54} color="var(--secondary)" />
                <h3>Order Confirmed!</h3>
                <div className="tabular" style={{ color: "var(--muted)", marginBottom: 14 }}>Order ID: {createdRef}</div>
                <button className="btn-primary" style={{ width: "100%" }} onClick={() => setTab("track")}>
                  Track order live
                </button>
              </div>
            )}
          </div>
        )}

        {tab === "track" && tracked && (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <MapView
              riders={assignedRider && !["DELIVERED", "FAILED", "CANCELLED", "CREATED"].includes(tracked.status) ? [assignedRider] : []}
              focusOrder={tracked}
              height={230}
            />
            <div className="sheet">
              <div className="sheet-handle" />
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div>
                  <div style={{ fontSize: 12, color: "var(--muted)" }}>{tracked.ref}</div>
                  <div className="tabular" style={{ fontSize: 22, fontWeight: 800 }}>
                    {tracked.status === "DELIVERED" ? "Delivered!" : tracked.status === "CREATED" ? "Finding best rider..." : `ETA ${tracked.etaMinutes} min`}
                  </div>
                </div>
                <StatusChip status={tracked.status} pulse={!["DELIVERED", "FAILED", "CANCELLED"].includes(tracked.status)} />
              </div>

              {assignedRider ? (
                <div className="card" style={{ marginTop: 12, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 10, flex: 1, minWidth: 180 }}>
                    <AvatarWithPresenceDot name={assignedRider.name} online={assignedRider.onShift} />
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 700, fontSize: 14 }}>{assignedRider.name}</div>
                      <div style={{ fontSize: 11, color: "var(--muted)" }}>{assignedRider.vehicleIcon} {assignedRider.vehicleType} • {assignedRider.plate} • ★ {assignedRider.rating}</div>
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 6, flexShrink: 0 }}>
                    <button style={{ padding: 8, minHeight: 38, width: 38 }} aria-label="Call rider"><Phone size={15} /></button>
                    <button style={{ padding: 8, minHeight: 38, width: 38 }} aria-label="Chat rider"><MessageSquare size={15} /></button>
                  </div>
                </div>
              ) : (
                <div className="card" style={{ marginTop: 12, color: "var(--muted)", fontSize: 13 }}>
                  Our AI dispatcher is matching the nearest verified rider. Location sharing starts after pickup.
                </div>
              )}

              {tracked.status !== "DELIVERED" && (
                <div className="card" style={{ marginTop: 10, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap", background: "var(--primary-soft)", borderColor: "var(--primary)" }}>
                  <div>
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>Delivery OTP (share with rider)</div>
                    <div className="tabular" style={{ fontSize: 20, fontWeight: 800, letterSpacing: 2 }}>{tracked.otp}</div>
                  </div>
                  <button style={{ minHeight: 36, padding: "6px 12px", flexShrink: 0 }} onClick={() => navigator.clipboard?.writeText(tracked.otp)}>
                    <Copy size={14} /> Copy
                  </button>
                </div>
              )}

              {tracked.status === "DELIVERED" && (
                <div className="card" style={{ marginTop: 12 }}>
                  <div style={{ fontWeight: 700, marginBottom: 6 }}>Rate your delivery</div>
                  <RatingStars value={rating} onChange={setRating} />
                  <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
                    {[0, 20, 50, 100].map((t) => (
                      <button key={t} className={tip === t ? "btn-teal" : undefined} style={{ flex: 1, minHeight: 34, fontSize: 12 }} onClick={() => setTip(t)}>
                        {t === 0 ? "No tip" : `₹${t}`}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div style={{ marginTop: 14 }}>
                <OrderTimeline steps={tracked.timeline} current={tracked.status} />
              </div>
            </div>
          </div>
        )}

        {tab === "orders" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {(["active", "completed", "cancelled"] as const).map((t) => (
                <button key={t} className={orderTab === t ? "btn-primary" : undefined} style={{ flex: "1 1 90px", fontSize: 12, padding: "8px 6px", textTransform: "capitalize" }} onClick={() => setOrderTab(t)}>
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
                <div key={o.id} className="card card-hover" style={{ cursor: "pointer" }} onClick={() => { setSelectedOrder(o); setTab("track"); }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <strong>{o.ref}</strong>
                    <StatusChip status={o.status} />
                  </div>
                  <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 6 }}>{o.pickup} → {o.drop}</div>
                  <div className="tabular" style={{ fontWeight: 700, marginTop: 6 }}>₹{o.priceInr}</div>
                </div>
              ))}
            {orderTab === "cancelled" && <EmptyState title="No cancelled orders" subtitle="Your delivery history looks clean." />}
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
            <button className="card" style={{ justifyContent: "space-between" }} onClick={onToggleTheme}>
              <span>Theme mode</span>
              <span>{dark ? "Dark" : "Light"}</span>
            </button>
            <button className="card" style={{ justifyContent: "space-between" }} onClick={() => setOnboarded(false)}>
              <span>Preview Onboarding &amp; OTP</span>
              <ShieldCheck size={16} />
            </button>
            <div className="card" style={{ fontSize: 13, color: "var(--muted)" }}>
              Privacy: Location sharing stops immediately once an order is delivered. Download or delete your data anytime.
            </div>
            <button className="btn-danger" style={{ width: "100%" }} onClick={onLogout}>
              <LogOut size={16} /> Sign out
            </button>
          </div>
        )}
      </div>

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
            <div className="card" style={{ color: "var(--muted)", fontSize: 13 }}>No order updates yet.</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {notifications.map((n) => (
                <div key={n.id} className="card" style={{ padding: 12, borderColor: n.status !== "read" ? "var(--primary)" : "var(--border)" }}>
                  <div style={{ fontWeight: 700, fontSize: 13 }}>{n.event_type}</div>
                  <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>{n.payload?.message || "Delivery update"}</div>
                  <div className="tabular" style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>{new Date(n.created_at).toLocaleString()}</div>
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
