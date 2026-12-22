import { useState } from "react";
import {
  Activity,
  Bell,
  Bot,
  ChevronLeft,
  ChevronRight,
  Download,
  LayoutDashboard,
  LogOut,
  Map,
  Moon,
  Package,
  Search,
  Settings,
  Shield,
  Sparkles,
  Sun,
  Truck,
  Users,
  X,
} from "lucide-react";
import { Area, AreaChart, Bar, BarChart, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis } from "recharts";
import {
  AppNotification,
  DispatchDecisionLogEntry,
  DispatchMode,
  ModelInfo,
  OrderItem,
  OrderStatus,
  RiderInfo,
} from "../data/types";
import { AvatarWithPresenceDot, KpiTile, OrderTimeline, StatusChip } from "../ui/components";
import { MapView } from "../ui/MapView";

interface Props {
  userName?: string;
  userRole?: string;
  orders: OrderItem[];
  riders: RiderInfo[];
  logs: DispatchDecisionLogEntry[];
  notifications: AppNotification[];
  modelInfo: ModelInfo;
  dispatchMode: DispatchMode;
  dark: boolean;
  onToggleTheme: () => void;
  onLogout: () => void;
  onMarkRead: (id: string) => void;
  onMarkAllRead: () => void;
  onChangeDispatchMode: (mode: DispatchMode) => void;
  onManualAssign: (orderId: string, riderId: string, reason: string) => void;
  onAiAutoAssign: (orderIds?: string[]) => void;
  onForceLogout: (riderId: string) => void;
}

type Section = "dashboard" | "map" | "orders" | "riders" | "rules" | "reports" | "rbac" | "audit";

const ORDERS_PER_HOUR = [
  { hr: "12p", n: 24 },
  { hr: "1p", n: 41 },
  { hr: "2p", n: 33 },
  { hr: "3p", n: 28 },
  { hr: "4p", n: 38 },
  { hr: "5p", n: 52 },
  { hr: "6p", n: 64 },
  { hr: "7p", n: 58 },
];

const VEHICLE_MIX = [
  { name: "EV Scooter", value: 48, color: "#3f51f5" },
  { name: "Motorbike", value: 26, color: "#0d9488" },
  { name: "Reefer Van", value: 14, color: "#7c3aed" },
  { name: "Mini Truck", value: 12, color: "#d97706" },
];

const MODE_LABEL: Record<DispatchDecisionLogEntry["mode"], { text: string; color: string }> = {
  manual: { text: "Manual", color: "var(--st-assigned)" },
  ai_auto: { text: "AI Auto", color: "var(--st-in-transit)" },
  ai_suggested_approved: { text: "AI Approved", color: "var(--secondary)" },
  ai_unassigned: { text: "AI Unassigned", color: "var(--st-failed)" },
};

function explainEligibility(rider: RiderInfo, order: OrderItem): string[] {
  const reasons: string[] = [];
  if (!rider.onShift) reasons.push("Rider is off shift");
  if (order.tempControl && !rider.coldChain) reasons.push("No cold storage");
  if (order.fragile && rider.trustScore < 0.75) reasons.push("Trust score < 0.75 for fragile order");
  if (order.weightKg > rider.capacityKg) reasons.push(`Too heavy (max ${rider.capacityKg} kg)`);
  if (order.codAmount > 0 && rider.codHeld + order.codAmount > rider.codCap) reasons.push("COD cap reached");
  if (rider.shiftHoursLeft < 0.8) reasons.push("Shift ending soon");
  return reasons;
}

export function AdminApp({
  userName = "Admin",
  userRole = "admin",
  orders,
  riders,
  logs,
  notifications,
  modelInfo,
  dispatchMode,
  dark,
  onToggleTheme,
  onLogout,
  onMarkRead,
  onMarkAllRead,
  onChangeDispatchMode,
  onManualAssign,
  onAiAutoAssign,
  onForceLogout,
}: Props) {
  const [section, setSection] = useState<Section>("dashboard");
  const [collapsed, setCollapsed] = useState(false);
  const [search, setSearch] = useState("");
  const [viewMode, setViewMode] = useState<"table" | "kanban">("table");
  const [showTraffic, setShowTraffic] = useState(true);
  const [drawerOrder, setDrawerOrder] = useState<OrderItem | null>(null);
  const [selectedRider, setSelectedRider] = useState<RiderInfo | null>(null);
  const [manualReason, setManualReason] = useState("Manual admin allotment");
  const [logFilter, setLogFilter] = useState<string>("all");
  const [selectedLog, setSelectedLog] = useState<DispatchDecisionLogEntry | null>(null);
  const [notifOpen, setNotifOpen] = useState(false);
  const [ruleTrust, setRuleTrust] = useState(0.75);
  const [ruleBatch, setRuleBatch] = useState(3);
  const [ruleTraffic, setRuleTraffic] = useState(1.2);

  const pendingOrders = orders.filter((o) => o.status === "CREATED");
  const lateOrders = orders.filter((o) => o.lateAlert);
  const staleRiders = riders.filter((r) => r.staleGps);
  const codAlerts = riders.filter((r) => r.codHeld / Math.max(1, r.codCap) >= 0.85);
  const unreadNotifs = notifications.filter((n) => n.status !== "read");
  const sosAlerts = notifications.filter((n) => n.event_type === "rider.sos" && n.status !== "read");
  const totalAlertCount = unreadNotifs.length + pendingOrders.length + staleRiders.length + codAlerts.length;

  const filteredOrders = orders.filter(
    (o) =>
      o.ref.toLowerCase().includes(search.toLowerCase()) ||
      o.customerName.toLowerCase().includes(search.toLowerCase()) ||
      o.drop.toLowerCase().includes(search.toLowerCase())
  );

  const filteredLogs = logs.filter((l) => logFilter === "all" || l.mode === logFilter);

  const navItems: { id: Section; label: string; icon: React.ReactNode }[] = [
    { id: "dashboard", label: "Dashboard", icon: <LayoutDashboard size={18} /> },
    { id: "map", label: "Live Map", icon: <Map size={18} /> },
    { id: "orders", label: "Orders", icon: <Package size={18} /> },
    { id: "riders", label: "Riders & Fleet", icon: <Truck size={18} /> },
    { id: "rules", label: "AI Dispatch Rules", icon: <Bot size={18} /> },
    { id: "reports", label: "Reports", icon: <Activity size={18} /> },
    { id: "rbac", label: "Access Control", icon: <Shield size={18} /> },
    { id: "audit", label: "Allocation & Audit Log", icon: <Users size={18} /> },
  ];

  function exportCsv() {
    const header = "id,order_ref,mode,rider_name,model_version,predicted_score,predicted_eta_min,reason,created_at\n";
    const rows = logs
      .map((l) => `${l.id},${l.order_ref},${l.mode},"${l.rider_name || ""}",${l.model_version || ""},${l.predicted_score ?? ""},${l.predicted_eta_min ?? ""},"${l.reason.replace(/"/g, '""')}",${l.created_at}`)
      .join("\n");
    const blob = new Blob([header + rows], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "dispatchlive-allocation-log.csv";
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className={`admin-shell ${collapsed ? "collapsed" : ""}`}>
      {/* Left Navigation Rail */}
      <aside className="admin-rail">
        <div style={{ display: "flex", alignItems: "center", justifyContent: collapsed ? "center" : "space-between", padding: "4px 6px 14px" }}>
          {!collapsed && (
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <div style={{ width: 28, height: 28, borderRadius: 8, background: "var(--primary)", color: "#fff", display: "grid", placeItems: "center", fontWeight: 800 }}>D</div>
              <span style={{ fontWeight: 800, fontSize: 16 }}>DispatchLive</span>
            </div>
          )}
          <button className="btn-ghost" style={{ padding: 6, minHeight: 34 }} onClick={() => setCollapsed((c) => !c)} aria-label="Collapse sidebar">
            {collapsed ? <ChevronRight size={16} /> : <ChevronLeft size={16} />}
          </button>
        </div>

        {navItems.map((item) => (
          <button key={item.id} className={`rail-btn ${section === item.id ? "active" : ""}`} onClick={() => setSection(item.id)}>
            {item.icon}
            {!collapsed && <span>{item.label}</span>}
          </button>
        ))}
      </aside>

      {/* Main Content */}
      <div style={{ display: "flex", flexDirection: "column", minWidth: 0 }}>
        <header className="admin-topbar">
          <div style={{ position: "relative", flex: 1, maxWidth: 400 }}>
            <Search size={15} style={{ position: "absolute", left: 12, top: 14, color: "var(--muted)" }} />
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search orders, riders, refs... (/)" style={{ paddingLeft: 36 }} />
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <span className="chip" style={{ background: dispatchMode === "ai_auto" ? "var(--secondary-soft)" : "var(--primary-soft)", color: dispatchMode === "ai_auto" ? "var(--secondary)" : "var(--primary)", fontSize: 11 }}>
              <Sparkles size={12} /> {dispatchMode === "ai_auto" ? "AI Auto" : dispatchMode === "ai_suggest" ? "AI Suggest" : "Manual"}
            </span>
            <button className="btn-teal" style={{ minHeight: 38, padding: "6px 10px", fontSize: 12 }} onClick={() => onAiAutoAssign()} disabled={pendingOrders.length === 0}>
              <Bot size={15} /> AI Auto-Allot ({pendingOrders.length})
            </button>
            <button className="btn-ghost" style={{ padding: 6, minHeight: 38 }} onClick={onToggleTheme} aria-label="Toggle theme">
              {dark ? <Sun size={17} /> : <Moon size={17} />}
            </button>
            <button
              className="btn-ghost"
              style={{ padding: 6, minHeight: 38, position: "relative" }}
              onClick={() => setNotifOpen(true)}
              aria-label="Notifications"
            >
              <Bell size={17} />
              {totalAlertCount > 0 && (
                <span
                  style={{
                    position: "absolute",
                    top: 2,
                    right: 2,
                    minWidth: 16,
                    height: 16,
                    borderRadius: 99,
                    background: sosAlerts.length > 0 ? "var(--st-failed)" : "var(--primary)",
                    color: "#fff",
                    fontSize: 10,
                    fontWeight: 800,
                    display: "grid",
                    placeItems: "center",
                    padding: "0 4px",
                  }}
                >
                  {totalAlertCount}
                </span>
              )}
            </button>
            <button style={{ minHeight: 38, padding: "6px 10px", fontSize: 12 }} onClick={onLogout} title={`Signed in as ${userName} (${userRole})`}>
              <LogOut size={14} /> Out
            </button>
          </div>
        </header>

        <main style={{ padding: 20, display: "flex", flexDirection: "column", gap: 16 }}>
          {section === "dashboard" && (
            <>
              <div className="grid-kpis">
                <KpiTile label="Active Orders" value={orders.filter((o) => !["DELIVERED", "CANCELLED"].includes(o.status)).length} delta="+14%" spark={[12, 18, 15, 22, 28, 25, 31]} />
                <KpiTile label="Riders Online" value={riders.filter((r) => r.onShift).length} delta="80%" spark={[3, 4, 4, 5, 4, 4, 4]} accent="var(--secondary)" />
                <KpiTile label="On-Time %" value="96.4%" delta="+1.8%" spark={[92, 93, 95, 94, 96, 95, 96]} accent="var(--st-delivered)" />
                <KpiTile label="Pending Dispatch" value={pendingOrders.length} delta={dispatchMode} spark={[5, 4, 3, 6, 4, 3, pendingOrders.length]} accent="var(--st-at-pickup)" />
                <KpiTile label="AI Model R²" value={modelInfo.metrics?.score_r2.toFixed(3) || "0.975"} delta={modelInfo.version} spark={[90, 93, 95, 96, 97, 97, 98]} accent="var(--st-in-transit)" />
              </div>

              <div className="grid-12">
                <div className="card col-8">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                    <h3 style={{ margin: 0 }}>Live Fleet Overview</h3>
                    <button style={{ minHeight: 34, fontSize: 12 }} onClick={() => setSection("map")}>Open Full Map</button>
                  </div>
                  <MapView riders={riders} orders={orders} height={310} showTraffic={showTraffic} onSelectRider={setSelectedRider} />
                </div>

                <div className="card col-4" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <h3 style={{ margin: 0 }}>Actionable Alerts</h3>
                    <button style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }} onClick={() => setNotifOpen(true)}>
                      View all ({totalAlertCount})
                    </button>
                  </div>
                  {sosAlerts.map((n) => (
                    <div key={n.id} style={{ padding: 10, borderRadius: 12, background: "rgba(220,38,38,0.16)", border: "1px solid var(--st-failed)", fontSize: 12 }}>
                      <div style={{ fontWeight: 800, color: "var(--st-failed)" }}>🚨 SOS ALERT: {n.payload?.rider_name || "Rider"}</div>
                      <div style={{ marginTop: 3 }}>{n.payload?.message}</div>
                      <div style={{ display: "flex", gap: 6, marginTop: 8, flexWrap: "wrap" }}>
                        {n.payload?.lat != null && n.payload?.lng != null && (
                          <a href={`https://maps.google.com/?q=${n.payload.lat},${n.payload.lng}`} target="_blank" rel="noreferrer">
                            <button style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }}>Open Map</button>
                          </a>
                        )}
                        <button className="btn-danger" style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }} onClick={() => onMarkRead(n.id)}>
                          Acknowledge
                        </button>
                      </div>
                    </div>
                  ))}
                  {pendingOrders.map((o) => (
                    <div key={o.id} style={{ padding: 10, borderRadius: 12, background: "var(--surface-alt)", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                      <div>
                        <div style={{ fontSize: 13, fontWeight: 700 }}>Unassigned: {o.ref}</div>
                        <div style={{ fontSize: 11, color: "var(--muted)" }}>{o.tempControl ? "Cold chain needed • " : ""}{o.weightKg} kg</div>
                      </div>
                      <button style={{ minHeight: 32, padding: "4px 10px", fontSize: 12 }} onClick={() => setDrawerOrder(o)}>Allot</button>
                    </div>
                  ))}
                  {staleRiders.map((r) => (
                    <div key={r.id} style={{ padding: 10, borderRadius: 12, background: "rgba(220,38,38,0.1)", border: "1px solid rgba(220,38,38,0.3)", fontSize: 12 }}>
                      <strong>Stale GPS (&gt;60s):</strong> {r.name}
                    </div>
                  ))}
                  {codAlerts.map((r) => (
                    <div key={r.id} style={{ padding: 10, borderRadius: 12, background: "rgba(217,119,6,0.1)", border: "1px solid rgba(217,119,6,0.3)", fontSize: 12 }}>
                      <strong>COD near cap:</strong> {r.name} (₹{r.codHeld}/₹{r.codCap})
                    </div>
                  ))}
                </div>

                <div className="card col-8">
                  <h3 style={{ marginTop: 0 }}>Orders per Hour</h3>
                  <div style={{ height: 220 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={ORDERS_PER_HOUR}>
                        <XAxis dataKey="hr" stroke="var(--muted)" fontSize={12} />
                        <Tooltip />
                        <Area type="monotone" dataKey="n" stroke="#3f51f5" fill="#3f51f5" fillOpacity={0.18} strokeWidth={2.5} />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                </div>

                <div className="card col-4">
                  <h3 style={{ marginTop: 0 }}>Vehicle Mix</h3>
                  <div style={{ height: 220 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <PieChart>
                        <Pie data={VEHICLE_MIX} dataKey="value" innerRadius={48} outerRadius={80} paddingAngle={3}>
                          {VEHICLE_MIX.map((e, i) => <Cell key={i} fill={e.color} />)}
                        </Pie>
                        <Tooltip />
                      </PieChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              </div>
            </>
          )}

          {section === "map" && (
            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
                <h3 style={{ margin: 0 }}>Live Operations Map</h3>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button className={showTraffic ? "btn-primary" : undefined} onClick={() => setShowTraffic((t) => !t)}>
                    Traffic: {showTraffic ? "ON" : "OFF"}
                  </button>
                  <span className="chip" style={{ background: "rgba(234,88,12,0.14)", color: "var(--st-picked-up)" }}>28°C • Light Rain</span>
                </div>
              </div>
              <MapView riders={riders} orders={orders} height={540} showTraffic={showTraffic} onSelectRider={setSelectedRider} />
            </div>
          )}

          {section === "orders" && (
            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 14 }}>
                <h3 style={{ margin: 0 }}>Orders &amp; Allotment</h3>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button className={viewMode === "table" ? "btn-primary" : undefined} onClick={() => setViewMode("table")}>Table</button>
                  <button className={viewMode === "kanban" ? "btn-primary" : undefined} onClick={() => setViewMode("kanban")}>Kanban</button>
                  <button className="btn-teal" onClick={() => onAiAutoAssign()} disabled={pendingOrders.length === 0}>
                    <Sparkles size={14} /> AI Auto-Allot All
                  </button>
                  <button onClick={exportCsv}><Download size={14} /> CSV</button>
                </div>
              </div>

              {viewMode === "table" ? (
                <div style={{ overflowX: "auto" }}>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Ref</th>
                        <th>Customer</th>
                        <th>Route</th>
                        <th>Requirements</th>
                        <th>Status</th>
                        <th>Rider</th>
                        <th>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredOrders.map((o) => (
                        <tr key={o.id}>
                          <td className="tabular" style={{ fontWeight: 700 }}>{o.ref}</td>
                          <td>{o.customerName}</td>
                          <td style={{ fontSize: 12, color: "var(--muted)" }}>{o.pickup.split(",")[0]} → {o.drop.split(",")[0]}</td>
                          <td>
                            <span style={{ fontSize: 12 }}>
                              {o.weightKg}kg {o.tempControl ? "❄" : ""} {o.fragile ? "⚠" : ""} {o.codAmount > 0 ? `COD ₹${o.codAmount}` : ""}
                            </span>
                          </td>
                          <td><StatusChip status={o.status} /></td>
                          <td>{o.assignedRiderName || <span style={{ color: "var(--muted)" }}>Unassigned</span>}</td>
                          <td>
                            <button style={{ minHeight: 34, padding: "4px 10px", fontSize: 12 }} onClick={() => setDrawerOrder(o)}>
                              {o.status === "CREATED" ? "Allot (Manual / AI)" : "Details"}
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 12 }}>
                  {(["CREATED", "ASSIGNED", "IN_TRANSIT", "DELIVERED", "FAILED"] as OrderStatus[]).map((col) => (
                    <div key={col} style={{ background: "var(--surface-alt)", borderRadius: 12, padding: 10 }}>
                      <div style={{ fontWeight: 700, fontSize: 12, marginBottom: 8 }}>{col}</div>
                      {filteredOrders.filter((o) => o.status === col).map((o) => (
                        <div key={o.id} className="card" style={{ padding: 10, marginBottom: 8, cursor: "pointer" }} onClick={() => setDrawerOrder(o)}>
                          <div style={{ fontWeight: 700, fontSize: 13 }}>{o.ref}</div>
                          <div style={{ fontSize: 11, color: "var(--muted)" }}>{o.customerName} • ₹{o.priceInr}</div>
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {section === "riders" && (
            <div className="card">
              <h3 style={{ marginTop: 0 }}>Riders &amp; Vehicles</h3>
              <div style={{ overflowX: "auto" }}>
                <table className="table">
                  <thead><tr><th>Rider</th><th>Vehicle</th><th>Status</th><th>Trust</th><th>Battery</th><th>COD Held</th><th>Actions</th></tr></thead>
                  <tbody>
                    {riders.map((r) => (
                      <tr key={r.id}>
                        <td style={{ display: "flex", alignItems: "center", gap: 8 }}>
                          <AvatarWithPresenceDot name={r.name} online={r.onShift} />
                          <div><div style={{ fontWeight: 700 }}>{r.name}</div><div style={{ fontSize: 11, color: "var(--muted)" }}>{r.phone}</div></div>
                        </td>
                        <td>{r.vehicleIcon} {r.vehicleType} ({r.capacityKg} kg){r.coldChain ? " ❄" : ""}</td>
                        <td><span className="chip" style={{ background: r.onShift ? "var(--secondary-soft)" : "var(--surface-alt)", color: r.onShift ? "var(--secondary)" : "var(--muted)" }}>{r.status}</span></td>
                        <td className="tabular">{r.trustScore.toFixed(2)}</td>
                        <td className="tabular">{r.batteryPct}%</td>
                        <td className="tabular">₹{r.codHeld} / ₹{r.codCap}</td>
                        <td><button style={{ minHeight: 32, padding: "4px 10px", fontSize: 12 }} onClick={() => onForceLogout(r.id)}>Force Logout</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {section === "rules" && (
            <div className="grid-12">
              <div className="card col-8" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
                <h3 style={{ margin: 0 }}>Dispatch Allotment Mode (Manual vs AI/ML)</h3>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 10 }}>
                  {[
                    { id: "manual", title: "Manual Only", desc: "Admin allots every order by hand" },
                    { id: "ai_suggest", title: "AI Suggest (HITL)", desc: "ML ranks riders; admin approves" },
                    { id: "ai_auto", title: "AI Auto-Allot", desc: "ML assigns automatically & logs" },
                  ].map((m) => (
                    <button
                      key={m.id}
                      onClick={() => onChangeDispatchMode(m.id as DispatchMode)}
                      className="card"
                      style={{
                        flexDirection: "column",
                        alignItems: "flex-start",
                        borderColor: dispatchMode === m.id ? "var(--primary)" : "var(--border)",
                        background: dispatchMode === m.id ? "var(--primary-soft)" : "var(--surface)",
                      }}
                    >
                      <span style={{ fontWeight: 800 }}>{m.title}</span>
                      <span style={{ fontSize: 12, color: "var(--muted)", fontWeight: 400 }}>{m.desc}</span>
                    </button>
                  ))}
                </div>

                <div>
                  <label style={{ fontSize: 13, fontWeight: 600 }}>Minimum fragile trust score: <span className="tabular">{ruleTrust.toFixed(2)}</span></label>
                  <input type="range" min={0.5} max={0.95} step={0.05} value={ruleTrust} onChange={(e) => setRuleTrust(Number(e.target.value))} style={{ padding: 0, minHeight: 28 }} />
                </div>
                <div>
                  <label style={{ fontSize: 13, fontWeight: 600 }}>Max batched orders per rider: <span className="tabular">{ruleBatch}</span></label>
                  <input type="range" min={1} max={6} step={1} value={ruleBatch} onChange={(e) => setRuleBatch(Number(e.target.value))} style={{ padding: 0, minHeight: 28 }} />
                </div>
                <div>
                  <label style={{ fontSize: 13, fontWeight: 600 }}>Live traffic multiplier: <span className="tabular">{ruleTraffic.toFixed(1)}x</span></label>
                  <input type="range" min={0.8} max={2.5} step={0.1} value={ruleTraffic} onChange={(e) => setRuleTraffic(Number(e.target.value))} style={{ padding: 0, minHeight: 28 }} />
                </div>
              </div>

              <div className="card col-4">
                <h3 style={{ marginTop: 0, display: "flex", alignItems: "center", gap: 8 }}><Settings size={16} /> Active AI/ML Model</h3>
                <div style={{ fontSize: 13, fontWeight: 700, color: "var(--primary)" }}>{modelInfo.version}</div>
                <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>{modelInfo.algorithm}</div>
                <div className="chip" style={{ marginTop: 10, background: "var(--secondary-soft)", color: "var(--secondary)" }}>
                  Local train • $0 SageMaker cost
                </div>
                <div style={{ marginTop: 14, display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                  <div className="card" style={{ padding: 10 }}>
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>Score R²</div>
                    <div className="tabular" style={{ fontSize: 18, fontWeight: 800 }}>{modelInfo.metrics?.score_r2}</div>
                  </div>
                  <div className="card" style={{ padding: 10 }}>
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>ETA MAE</div>
                    <div className="tabular" style={{ fontSize: 18, fontWeight: 800 }}>{modelInfo.metrics?.eta_mae_minutes}m</div>
                  </div>
                </div>
              </div>
            </div>
          )}

          {section === "reports" && (
            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                <h3 style={{ margin: 0 }}>Rider Performance &amp; Cost Analytics</h3>
                <button onClick={exportCsv}><Download size={14} /> Export CSV</button>
              </div>
              <div style={{ height: 260 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={riders.map((r) => ({ name: r.name.split(" ")[0], deliveries: r.deliveriesToday, earnings: r.earningsToday }))}>
                    <XAxis dataKey="name" stroke="var(--muted)" fontSize={12} />
                    <Tooltip />
                    <Bar dataKey="deliveries" fill="#3f51f5" radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          )}

          {section === "rbac" && (
            <div className="card">
              <h3 style={{ marginTop: 0 }}>Role-Based Access Control Matrix</h3>
              <div style={{ overflowX: "auto" }}>
                <table className="table">
                <thead><tr><th>Resource</th><th>super_admin</th><th>admin</th><th>dispatcher</th><th>rider</th><th>customer</th><th>auditor</th></tr></thead>
                <tbody>
                  {[
                    ["Manage orgs & settings", "✅", "Org", "—", "—", "—", "—"],
                    ["Manual & AI Auto-Allot", "✅", "✅", "✅", "—", "—", "—"],
                    ["View live fleet map", "✅", "✅", "✅", "Self", "Active only", "—"],
                    ["Allocation & Audit Log", "✅", "✅", "AI log", "—", "—", "Read-only"],
                    ["Export CSV reports", "✅", "✅", "—", "—", "—", "✅"],
                  ].map((row) => (
                    <tr key={row[0]}>
                      <td style={{ fontWeight: 600 }}>{row[0]}</td>
                      {row.slice(1).map((c, i) => <td key={i}>{c}</td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            </div>
          )}

          {section === "audit" && (
            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 14 }}>
                <div>
                  <h3 style={{ margin: 0 }}>Unified Allocation &amp; Audit Log (Read-Only)</h3>
                  <div style={{ fontSize: 12, color: "var(--muted)" }}>Tracks every manual allotment, AI auto-allotment, approved suggestion, and rejected rider reason.</div>
                </div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {["all", "ai_auto", "manual", "ai_suggested_approved", "ai_unassigned"].map((m) => (
                    <button key={m} className={logFilter === m ? "btn-primary" : undefined} style={{ minHeight: 34, padding: "4px 10px", fontSize: 12 }} onClick={() => setLogFilter(m)}>
                      {m}
                    </button>
                  ))}
                  <button style={{ minHeight: 34, padding: "4px 10px", fontSize: 12 }} onClick={exportCsv}><Download size={13} /> CSV</button>
                </div>
              </div>
              <div style={{ overflowX: "auto" }}>
                <table className="table">
                  <thead><tr><th>Timestamp</th><th>Order</th><th>Mode</th><th>Rider</th><th>AI Score</th><th>ETA</th><th>Decided By</th><th>Reason</th></tr></thead>
                  <tbody>
                    {filteredLogs.map((l) => (
                      <tr key={l.id} style={{ cursor: "pointer" }} onClick={() => setSelectedLog(l)}>
                        <td className="tabular" style={{ fontSize: 12 }}>{l.created_at}</td>
                        <td style={{ fontWeight: 700 }}>{l.order_ref}</td>
                        <td>
                          <span className="chip" style={{ color: MODE_LABEL[l.mode].color, background: `color-mix(in srgb, ${MODE_LABEL[l.mode].color} 14%, transparent)` }}>
                            {MODE_LABEL[l.mode].text}
                          </span>
                        </td>
                        <td>{l.rider_name || "—"}</td>
                        <td className="tabular">{l.predicted_score != null ? `${l.predicted_score.toFixed(1)}/100` : "—"}</td>
                        <td className="tabular">{l.predicted_eta_min ? `${l.predicted_eta_min}m` : "—"}</td>
                        <td style={{ fontSize: 12 }}>{l.decided_by}</td>
                        <td style={{ fontSize: 12, color: "var(--muted)", maxWidth: 260 }}>{l.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </main>
      </div>

      {/* Assignment Drawer (Manual OR AI/ML Auto-Allot) */}
      {drawerOrder && (
        <div className="drawer fade-slide">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <div>
              <div style={{ fontSize: 12, color: "var(--muted)" }}>Allot Order</div>
              <h3 style={{ margin: 0 }}>{drawerOrder.ref} • {drawerOrder.customerName}</h3>
            </div>
            <button className="btn-ghost" onClick={() => setDrawerOrder(null)}><X size={18} /></button>
          </div>
          <div className="card" style={{ marginBottom: 12 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <StatusChip status={drawerOrder.status} />
              <span className="tabular" style={{ fontWeight: 700 }}>₹{drawerOrder.priceInr}</span>
            </div>
            <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 8 }}>{drawerOrder.pickup} → {drawerOrder.drop}</div>
            <div style={{ fontSize: 12, marginTop: 6 }}>
              {drawerOrder.weightKg} kg • {drawerOrder.fragile ? "Fragile • " : ""}{drawerOrder.tempControl ? "Cold-chain • " : ""}{drawerOrder.urgency}
            </div>
          </div>

          {drawerOrder.status === "CREATED" && (
            <>
              <button
                className="btn-teal"
                style={{ width: "100%", marginBottom: 14 }}
                onClick={() => {
                  onAiAutoAssign([drawerOrder.id]);
                  setDrawerOrder(null);
                }}
              >
                <Bot size={16} /> AI/ML Auto-Allot Best Rider
              </button>

              <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 6 }}>Or Manual Allotment (pick rider):</div>
              <input value={manualReason} onChange={(e) => setManualReason(e.target.value)} placeholder="Reason for manual allotment (logged)" style={{ marginBottom: 10 }} />
              <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 14 }}>
                {riders.map((r) => {
                  const issues = explainEligibility(r, drawerOrder);
                  const eligible = issues.length === 0;
                  return (
                    <div key={r.id} className="card" style={{ padding: 12, opacity: eligible ? 1 : 0.6 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <div style={{ flex: 1, minWidth: 160 }}>
                          <div style={{ fontWeight: 700, fontSize: 13 }}>{r.vehicleIcon} {r.name}</div>
                          <div style={{ fontSize: 11, color: "var(--muted)" }}>
                            {r.vehicleType} • Trust {r.trustScore.toFixed(2)} • COD ₹{r.codHeld}/{r.codCap}
                          </div>
                        </div>
                        <button
                          className="btn-primary"
                          disabled={!eligible}
                          style={{ minHeight: 36, padding: "6px 12px", fontSize: 12, flexShrink: 0 }}
                          onClick={() => {
                            onManualAssign(drawerOrder.id, r.id, manualReason);
                            setDrawerOrder(null);
                          }}
                        >
                          Assign
                        </button>
                      </div>
                      {!eligible && <div style={{ fontSize: 11, color: "var(--st-failed)", marginTop: 4 }}>Why not: {issues.join(", ")}</div>}
                    </div>
                  );
                })}
              </div>
            </>
          )}

          <h4>Order Timeline</h4>
          <OrderTimeline steps={drawerOrder.timeline} current={drawerOrder.status} />
        </div>
      )}

      {selectedRider && (
        <div className="drawer fade-slide" style={{ width: "min(380px, 94vw)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <h3 style={{ margin: 0 }}>{selectedRider.name}</h3>
            <button className="btn-ghost" onClick={() => setSelectedRider(null)}><X size={18} /></button>
          </div>
          <p style={{ color: "var(--muted)", fontSize: 13 }}>{selectedRider.vehicleIcon} {selectedRider.vehicleType} • {selectedRider.plate}</p>
          <div className="card" style={{ fontSize: 13, display: "flex", flexDirection: "column", gap: 6 }}>
            <div>Rating: <strong>★ {selectedRider.rating}</strong></div>
            <div>Trust Score: <strong>{selectedRider.trustScore.toFixed(2)}</strong></div>
            <div>Battery / Range: <strong>{selectedRider.batteryPct}% ({selectedRider.rangeKm} km)</strong></div>
            <div>COD Held: <strong>₹{selectedRider.codHeld} / ₹{selectedRider.codCap}</strong></div>
          </div>
        </div>
      )}

      {notifOpen && (
        <div className="drawer fade-slide" style={{ width: "min(420px, 100vw)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
            <h3 style={{ margin: 0 }}>Notifications &amp; SOS Alerts</h3>
            <div style={{ display: "flex", gap: 6 }}>
              {unreadNotifs.length > 0 && (
                <button style={{ minHeight: 32, padding: "4px 8px", fontSize: 11 }} onClick={onMarkAllRead}>Mark all read</button>
              )}
              <button className="btn-ghost" style={{ minHeight: 32, padding: 6 }} onClick={() => setNotifOpen(false)}><X size={18} /></button>
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {notifications.length === 0 && pendingOrders.length === 0 && staleRiders.length === 0 && codAlerts.length === 0 && (
              <div className="card" style={{ color: "var(--muted)", fontSize: 13 }}>All clear — no notifications or alerts right now.</div>
            )}

            {notifications.map((n) => {
              const isSos = n.event_type === "rider.sos";
              const isUnread = n.status !== "read";
              return (
                <div
                  key={n.id}
                  className="card"
                  style={{
                    padding: 12,
                    borderColor: isSos && isUnread ? "var(--st-failed)" : isUnread ? "var(--primary)" : "var(--border)",
                    background: isSos && isUnread ? "rgba(220,38,38,0.12)" : "var(--surface)",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <strong style={{ fontSize: 13, color: isSos ? "var(--st-failed)" : "var(--text)" }}>
                      {isSos ? `🚨 SOS • ${n.payload?.rider_name || "Rider"}` : n.event_type}
                    </strong>
                    <span className="chip" style={{ fontSize: 10, padding: "2px 6px", background: isUnread ? "var(--primary-soft)" : "var(--surface-alt)", color: isUnread ? "var(--primary)" : "var(--muted)" }}>
                      {isUnread ? "Unread" : "Read"}
                    </span>
                  </div>
                  <div style={{ fontSize: 12, marginTop: 4 }}>{n.payload?.message || "System notification"}</div>
                  <div className="tabular" style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>{new Date(n.created_at).toLocaleString()}</div>
                  <div style={{ display: "flex", gap: 6, marginTop: 8, flexWrap: "wrap" }}>
                    {isSos && n.payload?.lat != null && n.payload?.lng != null && (
                      <a href={`https://maps.google.com/?q=${n.payload.lat},${n.payload.lng}`} target="_blank" rel="noreferrer">
                        <button style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }}>View GPS on Map</button>
                      </a>
                    )}
                    {isUnread && (
                      <button className={isSos ? "btn-danger" : "btn-primary"} style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }} onClick={() => onMarkRead(n.id)}>
                        {isSos ? "Acknowledge SOS" : "Mark read"}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}

            {staleRiders.map((r) => (
              <div key={`st-${r.id}`} className="card" style={{ padding: 12, borderColor: "var(--st-at-pickup)", fontSize: 12 }}>
                <strong>Stale GPS (&gt;60s):</strong> {r.name} ({r.vehicleType})
              </div>
            ))}
            {codAlerts.map((r) => (
              <div key={`cod-${r.id}`} className="card" style={{ padding: 12, borderColor: "var(--st-picked-up)", fontSize: 12 }}>
                <strong>COD cap warning:</strong> {r.name} holds ₹{r.codHeld} / ₹{r.codCap}
              </div>
            ))}
            {pendingOrders.map((o) => (
              <div key={`pend-${o.id}`} className="card" style={{ padding: 12, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <div style={{ fontSize: 12 }}>
                  <strong>Unassigned {o.ref}</strong> ({o.weightKg} kg)
                </div>
                <button style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }} onClick={() => { setNotifOpen(false); setDrawerOrder(o); }}>Allot</button>
              </div>
            ))}
          </div>
        </div>
      )}

      {selectedLog && (
        <div className="modal-backdrop" onClick={() => setSelectedLog(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h3 style={{ margin: 0 }}>Allocation Decision Detail • {selectedLog.order_ref}</h3>
              <button className="btn-ghost" onClick={() => setSelectedLog(null)}><X size={18} /></button>
            </div>
            <p style={{ fontSize: 13, color: "var(--muted)" }}>
              Mode: <strong>{selectedLog.mode}</strong> • Model: <strong>{selectedLog.model_version || "manual"}</strong> • By: <strong>{selectedLog.decided_by}</strong>
            </p>
            <div className="card" style={{ marginBottom: 12, fontSize: 13 }}>{selectedLog.reason}</div>
            {selectedLog.rejected_riders && selectedLog.rejected_riders.length > 0 && (
              <>
                <h4 style={{ marginBottom: 6 }}>Why not other riders?</h4>
                {selectedLog.rejected_riders.map((rr) => (
                  <div key={rr.rider_id} style={{ fontSize: 12, color: "var(--st-failed)", marginBottom: 4 }}>
                    • <strong>{rr.rider_name}</strong>: {rr.reasons.join(", ")}
                  </div>
                ))}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
