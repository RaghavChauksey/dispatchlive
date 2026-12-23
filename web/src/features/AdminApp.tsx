import { useEffect, useState } from "react";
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
  Plus,
  Search,
  Sparkles,
  Sun,
  Truck,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis } from "recharts";
import { apiDownloadCsv, apiFetch } from "../api/client";
import {
  AppNotification,
  AuditLogRecord,
  CodDepositRecord,
  CustomerSummary,
  DispatchLogRecord,
  DispatchMode,
  DispatchSuggestResponse,
  ModelInfo,
  OrderRecord,
  OrgSettings,
  ReportSummary,
  RiderApplicationRecord,
  RiderLocationRecord,
  RiderRecord,
} from "../data/types";
import { AvatarWithPresenceDot, KpiTile, StatusChip } from "../ui/components";
import { getRiderColor, MapView, RouteOption, TrafficHotspot } from "../ui/MapView";

interface Props {
  userName: string;
  userRole: string;
  orders: OrderRecord[];
  riders: RiderRecord[];
  locations: RiderLocationRecord[];
  customers: CustomerSummary[];
  applications: RiderApplicationRecord[];
  dispatchLogs: DispatchLogRecord[];
  auditLogs: AuditLogRecord[];
  notifications: AppNotification[];
  modelInfo: ModelInfo | null;
  orgSettings: OrgSettings | null;
  reportSummary: ReportSummary | null;
  dark: boolean;
  onToggleTheme: () => void;
  onRefresh: () => void;
  onMarkRead: (id: string) => void;
  onMarkAllRead: () => void;
  onNotify: (msg: string) => void;
  onLogout: () => void;
}

type Section = "dashboard" | "map" | "orders" | "riders" | "customers" | "rules" | "reports" | "audit";

export function AdminApp({
  userName,
  userRole,
  orders,
  riders,
  locations,
  customers,
  applications,
  dispatchLogs,
  auditLogs,
  notifications,
  modelInfo,
  orgSettings,
  reportSummary,
  dark,
  onToggleTheme,
  onRefresh,
  onMarkRead,
  onMarkAllRead,
  onNotify,
  onLogout,
}: Props) {
  const [section, setSection] = useState<Section>("dashboard");
  const [collapsed, setCollapsed] = useState(false);
  const [search, setSearch] = useState("");
  const [hotspots, setHotspots] = useState<TrafficHotspot[]>([]);
  const [trafficTileUrl, setTrafficTileUrl] = useState<string | null>(null);
  const [showHotspots, setShowHotspots] = useState(true);
  const [liveTrafficRatio, setLiveTrafficRatio] = useState(1.0);
  const [weather, setWeather] = useState<{ temperature_c: number | null; condition: string; weather_factor: number } | null>(null);

  useEffect(() => {
    const loadEnv = async () => {
      try {
        const [hs, wx] = await Promise.all([
          apiFetch<{ hotspots: TrafficHotspot[]; traffic_tile_url: string | null; max_traffic_ratio: number }>("/api/v1/routing/traffic-hotspots"),
          apiFetch<{ temperature_c: number | null; condition: string; weather_factor: number }>("/api/v1/routing/weather?lat=12.9716&lng=77.5946"),
        ]);
        setHotspots(hs.hotspots || []);
        setTrafficTileUrl(hs.traffic_tile_url);
        setLiveTrafficRatio(hs.max_traffic_ratio || 1.0);
        setWeather(wx);
      } catch {
        // ignore transient routing API errors
      }
    };
    loadEnv();
    const t = setInterval(loadEnv, 30000);
    return () => clearInterval(t);
  }, []);
  const [drawerOrder, setDrawerOrder] = useState<OrderRecord | null>(null);
  const [manualReason, setManualReason] = useState("Manual allotment");
  const [notifOpen, setNotifOpen] = useState(false);
  const [suggestModal, setSuggestModal] = useState<DispatchSuggestResponse | null>(null);
  const [selectedLog, setSelectedLog] = useState<DispatchLogRecord | null>(null);
  const [focusedMapOrder, setFocusedMapOrder] = useState<OrderRecord | null>(null);
  const [selectedMapRiderId, setSelectedMapRiderId] = useState<string | null>(null);
  const [logModeFilter, setLogModeFilter] = useState("all");
  const [createOpen, setCreateOpen] = useState(false);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"dispatcher" | "admin" | "auditor">("dispatcher");
  const [createdInviteToken, setCreatedInviteToken] = useState<string | null>(null);
  const [newOrder, setNewOrder] = useState({
    pickup_address: "MG Road Hub, Bengaluru",
    pickup_lat: 12.9716,
    pickup_lng: 77.5946,
    drop_address: "Indiranagar 12th Main",
    drop_lat: 12.9784,
    drop_lng: 77.6408,
    customer_contact: "+919845000001",
    weight_kg: 2.0,
    fragile: false,
    temp_control: false,
    is_bulky: false,
    narrow_lane: false,
    urgency: "normal",
    cod_amount: 0,
  });
  const [codDeposits, setCodDeposits] = useState<CodDepositRecord[]>([]);
  const canAudit = ["super_admin", "admin", "auditor"].includes(userRole);
  const canDispatch = ["super_admin", "admin", "dispatcher"].includes(userRole);
  const canManage = ["super_admin", "admin"].includes(userRole);

  useEffect(() => {
    if (!canManage) return;
    apiFetch<CodDepositRecord[]>("/api/v1/riders/cod/deposits").then(setCodDeposits).catch(() => {});
  }, [canManage, orders.length]);

  async function handleCodDeposit(id: string, action: "approve" | "reject") {
    try {
      await apiFetch(`/api/v1/riders/cod/deposits/${id}/${action}`, { method: "POST" });
      const fresh = await apiFetch<CodDepositRecord[]>("/api/v1/riders/cod/deposits");
      setCodDeposits(fresh);
      onRefresh();
      onNotify(`COD deposit ${action}d.`);
    } catch (e: any) {
      onNotify(e.message || "COD deposit action failed");
    }
  }

  const pendingOrders = orders.filter((o) => o.status === "CREATED");
  const staleLocations = locations.filter((l) => l.stale_gps_alert);
  const unreadNotifs = notifications.filter((n) => n.status !== "read");
  const sosAlerts = notifications.filter((n) => n.event_type === "rider.sos" && n.status !== "read");
  const totalAlerts = unreadNotifs.length + pendingOrders.length + staleLocations.length;
  const dispatchMode: DispatchMode = orgSettings?.dispatch_mode || "ai_suggest";

  const filteredOrders = orders.filter(
    (o) =>
      o.external_ref.toLowerCase().includes(search.toLowerCase()) ||
      o.drop_address.toLowerCase().includes(search.toLowerCase())
  );
  const filteredDispatchLogs = dispatchLogs.filter((l) => logModeFilter === "all" || l.mode === logModeFilter);

  async function runAiAutoAssign(orderIds?: string[]) {
    try {
      const res = await apiFetch<{ assigned_count: number; model_version: string; solver?: string; unassigned: unknown[] }>(
        "/api/v1/dispatch/auto-assign",
        {
          method: "POST",
          body: JSON.stringify({
            order_ids: orderIds,
            traffic_factor: liveTrafficRatio,
            weather_factor: weather?.weather_factor || 1.0,
          }),
        }
      );
      onRefresh();
      onNotify(`AI Auto-Allot assigned ${res.assigned_count} order(s) using ${res.model_version} (${res.unassigned.length} unassigned).`);
    } catch (e: any) {
      onNotify(e.message || "AI Auto-Allot failed");
    }
  }

  async function runAiSuggest() {
    try {
      const res = await apiFetch<DispatchSuggestResponse>("/api/v1/dispatch/suggest", {
        method: "POST",
        body: JSON.stringify({
          traffic_factor: liveTrafficRatio,
          weather_factor: weather?.weather_factor || 1.0,
        }),
      });
      setSuggestModal(res);
    } catch (e: any) {
      onNotify(e.message || "AI Suggest failed");
    }
  }

  async function approveSuggestions() {
    if (!suggestModal) return;
    try {
      await apiFetch("/api/v1/dispatch/approve", {
        method: "POST",
        body: JSON.stringify({
          assignments: suggestModal.suggestions.map((s) => ({
            order_id: s.order_id,
            rider_id: s.rider_id,
            chosen_vehicle_type: s.vehicle_type,
            solver_used: s.solver_used || suggestModal.solver,
            model_version: s.model_version,
            predicted_score: s.predicted_score,
            predicted_eta_min: s.eta_minutes,
            confidence: s.confidence,
            route_id: s.route_id,
            route_summary: s.route_summary,
            traffic_snapshot: s.traffic_snapshot,
            weather_snapshot: s.weather_snapshot,
            cost_breakdown: s.cost_breakdown,
            safety_gates_fired: s.safety_gates_fired,
            reason: s.reason,
            feature_snapshot: s.features,
            rejected_riders: s.rejected_riders,
          })),
        }),
      });
      setSuggestModal(null);
      onRefresh();
      onNotify("Approved AI suggestions and logged decisions.");
    } catch (e: any) {
      onNotify(e.message || "Approve failed");
    }
  }

  async function manualAssign(orderId: string, riderId: string) {
    try {
      await apiFetch(`/api/v1/orders/${orderId}/assign`, {
        method: "POST",
        body: JSON.stringify({ rider_id: riderId, reason: manualReason }),
      });
      setDrawerOrder(null);
      onRefresh();
      onNotify("Manual allotment saved & logged.");
    } catch (e: any) {
      onNotify(e.message || "Assignment failed");
    }
  }

  async function updateDispatchMode(mode: DispatchMode) {
    try {
      await apiFetch("/api/v1/orgs/settings", {
        method: "PATCH",
        body: JSON.stringify({ dispatch_mode: mode, auto_assign_enabled: mode === "ai_auto" }),
      });
      onRefresh();
      onNotify(`Dispatch mode updated to ${mode}`);
    } catch (e: any) {
      onNotify(e.message || "Failed to update mode");
    }
  }

  async function createOrderAdmin() {
    try {
      await apiFetch("/api/v1/orders", { method: "POST", body: JSON.stringify(newOrder) });
      setCreateOpen(false);
      onRefresh();
      onNotify("Order created in database.");
    } catch (e: any) {
      onNotify(e.message || "Order creation failed");
    }
  }

  async function createInvite() {
    try {
      const res = await apiFetch<{ invite_token: string; email: string; role: string }>("/api/v1/auth/invites", {
        method: "POST",
        body: JSON.stringify({ email: inviteEmail, role: inviteRole, expires_hours: 48 }),
      });
      setCreatedInviteToken(res.invite_token);
      onNotify(`Created single-use invite for ${res.email} (${res.role})`);
    } catch (e: any) {
      onNotify(e.message || "Invite creation failed");
    }
  }

  async function handleApplication(id: string, action: "approve" | "reject") {
    try {
      await apiFetch(`/api/v1/riders/applications/${id}/${action}`, { method: "POST" });
      onRefresh();
      onNotify(`Rider application ${action}d.`);
    } catch (e: any) {
      onNotify(e.message || "Action failed");
    }
  }

  async function forceLogout(userId: string) {
    try {
      await apiFetch(`/api/v1/auth/remote-logout/${userId}`, { method: "POST" });
      onRefresh();
      onNotify("Remote logout executed.");
    } catch (e: any) {
      onNotify(e.message || "Remote logout failed");
    }
  }

  const navItems: { id: Section; label: string; icon: React.ReactNode }[] = [
    { id: "dashboard", label: "Dashboard", icon: <LayoutDashboard size={18} /> },
    { id: "map", label: "Live Map", icon: <Map size={18} /> },
    { id: "orders", label: "Orders", icon: <Package size={18} /> },
    { id: "riders", label: "Riders & Apps", icon: <Truck size={18} /> },
    { id: "customers", label: "Customers", icon: <Users size={18} /> },
    { id: "rules", label: "AI Dispatch", icon: <Bot size={18} /> },
    { id: "reports", label: "Reports", icon: <Activity size={18} /> },
    { id: "audit", label: "Decision & Audit", icon: <Bell size={18} /> },
  ];

  return (
    <div className={`admin-shell ${collapsed ? "collapsed" : ""}`}>
      <aside className="admin-rail">
        <div style={{ display: "flex", alignItems: "center", justifyContent: collapsed ? "center" : "space-between", padding: "4px 6px 14px" }}>
          {!collapsed && <span style={{ fontWeight: 800, fontSize: 16 }}>DispatchLive</span>}
          <button className="btn-ghost" style={{ padding: 6, minHeight: 34 }} onClick={() => setCollapsed((c) => !c)}>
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

      <div style={{ display: "flex", flexDirection: "column", minWidth: 0 }}>
        <header className="admin-topbar">
          <div style={{ position: "relative", flex: 1, maxWidth: 380 }}>
            <Search size={15} style={{ position: "absolute", left: 12, top: 14, color: "var(--muted)" }} />
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search orders..." style={{ paddingLeft: 36 }} />
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <span className="chip" style={{ background: dispatchMode === "ai_auto" ? "var(--secondary-soft)" : "var(--primary-soft)", color: dispatchMode === "ai_auto" ? "var(--secondary)" : "var(--primary)", fontSize: 11 }}>
              <Sparkles size={12} /> {dispatchMode}
            </span>
            {canDispatch && (
              <button className="btn-teal" style={{ minHeight: 38, padding: "6px 10px", fontSize: 12 }} onClick={() => runAiAutoAssign()} disabled={pendingOrders.length === 0}>
                <Bot size={15} /> AI Auto-Allot ({pendingOrders.length})
              </button>
            )}
            <button className="btn-ghost" style={{ padding: 6, minHeight: 38 }} onClick={onToggleTheme}>{dark ? <Sun size={17} /> : <Moon size={17} />}</button>
            <button className="btn-ghost" style={{ padding: 6, minHeight: 38, position: "relative" }} onClick={() => setNotifOpen(true)}>
              <Bell size={17} />
              {totalAlerts > 0 && (
                <span style={{ position: "absolute", top: 2, right: 2, minWidth: 16, height: 16, borderRadius: 99, background: sosAlerts.length > 0 ? "var(--st-failed)" : "var(--primary)", color: "#fff", fontSize: 10, fontWeight: 800, display: "grid", placeItems: "center", padding: "0 4px" }}>
                  {totalAlerts}
                </span>
              )}
            </button>
            <button style={{ minHeight: 38, padding: "6px 10px", fontSize: 12 }} onClick={onLogout} title={`${userName} (${userRole})`}>
              <LogOut size={14} /> Out
            </button>
          </div>
        </header>

        <main style={{ padding: 16, display: "flex", flexDirection: "column", gap: 16 }}>
          {section === "dashboard" && (
            <>
              <div className="grid-kpis">
                <KpiTile label="Total Orders" value={orders.length} />
                <KpiTile label="Pending Dispatch" value={pendingOrders.length} accent="var(--st-at-pickup)" />
                <KpiTile label="Riders Online" value={riders.filter((r) => r.on_shift).length} accent="var(--secondary)" />
                <KpiTile label="On-Time %" value={`${reportSummary?.on_time_pct ?? 0}%`} accent="var(--st-delivered)" />
                <KpiTile label="OR-Tools" value={modelInfo?.ortools_available ? "Active" : "Fallback"} accent="var(--st-in-transit)" />
              </div>

              <div className="grid-12">
                <div className="card col-8">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
                    <h3 style={{ margin: 0 }}>Live Fleet Map</h3>
                    <button style={{ minHeight: 34, fontSize: 12 }} onClick={() => setSection("map")}>Full Map</button>
                  </div>
                  <MapView riders={locations} orders={orders} height={320} />
                </div>
                <div className="card col-4" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <h3 style={{ margin: 0 }}>Alerts ({totalAlerts})</h3>
                  {sosAlerts.map((n) => (
                    <div key={n.id} style={{ padding: 10, borderRadius: 10, background: "rgba(220,38,38,0.14)", border: "1px solid var(--st-failed)", fontSize: 12 }}>
                      <strong>🚨 SOS: {n.payload?.rider_name}</strong>
                      <div>{n.payload?.message}</div>
                      <button className="btn-danger" style={{ minHeight: 30, padding: "4px 8px", fontSize: 11, marginTop: 6 }} onClick={() => onMarkRead(n.id)}>Acknowledge</button>
                    </div>
                  ))}
                  {pendingOrders.slice(0, 4).map((o) => (
                    <div key={o.id} style={{ padding: 10, borderRadius: 10, background: "var(--surface-alt)", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                      <span style={{ fontSize: 12 }}><strong>{o.external_ref}</strong> unassigned</span>
                      <button style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }} onClick={() => setDrawerOrder(o)}>Allot</button>
                    </div>
                  ))}
                  {staleLocations.map((s) => (
                    <div key={s.rider_id} style={{ padding: 8, borderRadius: 10, border: "1px solid var(--st-at-pickup)", fontSize: 12 }}>
                      Stale GPS: Rider {s.rider_id.slice(0, 6)}
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}

          {section === "map" && (
            <div className="grid-12">
              <div className="card col-8">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
                  <h3 style={{ margin: 0 }}>Live Fleet, Traffic &amp; Hotspots</h3>
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                    <span className="chip" style={{ background: trafficTileUrl ? "rgba(22,163,74,0.14)" : "rgba(217,119,6,0.14)", color: trafficTileUrl ? "#16a34a" : "#d97706", fontSize: 11 }}>
                      {trafficTileUrl ? "TomTom Live Traffic" : "OSRM Roads (no live traffic key)"}
                    </span>
                    <button className={showHotspots ? "btn-primary" : undefined} style={{ minHeight: 34, padding: "4px 10px", fontSize: 12 }} onClick={() => setShowHotspots((v) => !v)}>
                      Traffic Overlay: {showHotspots ? "ON" : "OFF"}
                    </button>
                    {weather && (
                      <span className="chip" style={{ background: "var(--primary-soft)", color: "var(--primary)", fontSize: 11 }}>
                        {weather.temperature_c != null ? `${weather.temperature_c}°C • ` : ""}{weather.condition} ({weather.weather_factor}x)
                      </span>
                    )}
                  </div>
                </div>
                <MapView
                  riders={locations}
                  orders={orders}
                  focusOrder={focusedMapOrder}
                  routes={focusedMapOrder?.assigned_route ? [focusedMapOrder.assigned_route as RouteOption] : []}
                  selectedRouteId={focusedMapOrder?.assigned_route?.route_id || null}
                  hotspots={hotspots}
                  showHotspots={showHotspots}
                  trafficTileUrl={trafficTileUrl}
                  riderIds={riders.map((r) => r.id)}
                  selectedRiderId={selectedMapRiderId}
                  riderNames={Object.fromEntries(riders.map((r) => [r.id, r.name]))}
                  onSelectRider={(rid) => {
                    setFocusedMapOrder(null);
                    setSelectedMapRiderId((cur) => (cur === rid ? null : rid));
                  }}
                  onSelectOrder={(o) => setFocusedMapOrder(o)}
                  height={500}
                />
                {focusedMapOrder?.assigned_route && (
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginTop: 8, flexWrap: "wrap" }}>
                    <span className="chip" style={{ background: "var(--primary-soft)", color: "var(--primary)", fontSize: 11 }}>
                      Showing {focusedMapOrder.external_ref} fastest route • {focusedMapOrder.assigned_route.distance_km} km • ~{focusedMapOrder.assigned_route.eta_min} min • {focusedMapOrder.assigned_route.live_traffic ? "TomTom live traffic" : "OSRM free-flow"}
                    </span>
                    <button style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }} onClick={() => setFocusedMapOrder(null)}>Clear route</button>
                  </div>
                )}
                {riders.length > 0 && (
                  <div style={{ marginTop: 10, display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                    <span style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)", marginRight: 4 }}>Riders &amp; Paths:</span>
                    <button
                      style={{ minHeight: 26, padding: "2px 8px", fontSize: 11, fontWeight: selectedMapRiderId ? 500 : 700 }}
                      onClick={() => { setSelectedMapRiderId(null); setFocusedMapOrder(null); }}
                    >
                      All
                    </button>
                    {riders.map((r) => {
                      const c = getRiderColor(r.id, riders.map((x) => x.id));
                      const activeCount = orders.filter((o) => o.assigned_rider_id === r.id && !["DELIVERED", "CANCELLED"].includes(o.status) && o.assigned_route).length;
                      const sel = selectedMapRiderId === r.id;
                      return (
                        <button
                          key={r.id}
                          style={{
                            minHeight: 26,
                            padding: "2px 8px",
                            fontSize: 11,
                            display: "inline-flex",
                            alignItems: "center",
                            gap: 5,
                            borderColor: sel ? c : undefined,
                            background: sel ? `${c}22` : undefined,
                            fontWeight: sel ? 700 : 500,
                          }}
                          onClick={() => {
                            setFocusedMapOrder(null);
                            setSelectedMapRiderId((cur) => (cur === r.id ? null : r.id));
                          }}
                        >
                          <span style={{ width: 9, height: 9, borderRadius: "50%", background: c, display: "inline-block" }} />
                          <span>{r.name}</span>
                          {activeCount > 0 && <span style={{ color: "var(--muted)" }}>({activeCount})</span>}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
              <div className="card col-4">
                <h3 style={{ marginTop: 0 }}>Top 5 Congested Zones</h3>
                {hotspots.length === 0 ? (
                  <div style={{ fontSize: 13, color: "var(--muted)" }}>No recent rider GPS samples yet — hotspots compute automatically from live rider speeds.</div>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    {hotspots.map((h) => (
                      <div key={h.zone_id} className="card" style={{ padding: 10, borderColor: h.level === "severe" ? "var(--st-failed)" : h.level === "moderate" ? "var(--st-at-pickup)" : "var(--st-delivered)" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 700, fontSize: 13 }}>
                          <span>{h.label}</span>
                          <span className="tabular">{h.traffic_ratio}x</span>
                        </div>
                        <div style={{ fontSize: 11, color: "var(--muted)" }}>
                          Avg {h.avg_speed_kmh} km/h • {h.sample_count} pings • {h.level.toUpperCase()}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {section === "orders" && (
            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
                <h3 style={{ margin: 0 }}>Orders ({filteredOrders.length})</h3>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  {canDispatch && (
                    <>
                      <button className="btn-primary" onClick={() => setCreateOpen(true)}><Plus size={14} /> Create Order</button>
                      <button onClick={runAiSuggest}><Sparkles size={14} /> AI Suggest</button>
                      <button className="btn-teal" onClick={() => runAiAutoAssign()} disabled={pendingOrders.length === 0}><Bot size={14} /> AI Auto-Allot All</button>
                    </>
                  )}
                </div>
              </div>
              <div className="table-scroll">
                <table className="table">
                  <thead><tr><th>Ref</th><th>Route</th><th>Specs</th><th>Status</th><th>Rider</th><th>Action</th></tr></thead>
                  <tbody>
                    {filteredOrders.map((o) => (
                      <tr key={o.id}>
                        <td className="tabular" style={{ fontWeight: 700 }}>{o.external_ref}</td>
                        <td style={{ fontSize: 12, color: "var(--muted)" }}>{o.pickup_address} → {o.drop_address}</td>
                        <td style={{ fontSize: 12 }}>{o.weight_kg}kg {o.temp_control ? "❄" : ""} {o.fragile ? "⚠" : ""} {o.is_bulky ? "📦Bulky" : ""} {o.narrow_lane ? "↔Narrow" : ""} {o.cod_amount > 0 ? `COD ₹${o.cod_amount}` : ""}</td>
                        <td><StatusChip status={o.status} /></td>
                        <td>{o.assigned_rider_id ? riders.find((r) => r.id === o.assigned_rider_id)?.name || o.assigned_rider_id.slice(0, 6) : "—"}</td>
                        <td>
                          {canDispatch && o.status === "CREATED" && (
                            <button style={{ minHeight: 32, padding: "4px 8px", fontSize: 12 }} onClick={() => setDrawerOrder(o)}>Allot</button>
                          )}
                          {o.assigned_route && (
                            <button style={{ minHeight: 32, padding: "4px 8px", fontSize: 12 }} onClick={() => { setFocusedMapOrder(o); setSection("map"); }}>
                              View Path
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {section === "riders" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              {canManage && (
                <div className="card">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
                    <h3 style={{ margin: 0 }}>Rider Applications ({applications.filter((a) => a.status === "pending").length} pending)</h3>
                    <button className="btn-primary" onClick={() => { setCreatedInviteToken(null); setInviteOpen(true); }}><UserPlus size={14} /> Invite Staff</button>
                  </div>
                  {applications.length === 0 ? (
                    <div style={{ color: "var(--muted)", fontSize: 13 }}>No rider applications submitted yet.</div>
                  ) : (
                    <div className="table-scroll">
                      <table className="table">
                        <thead><tr><th>Plate</th><th>Vehicle</th><th>Cap (kg)</th><th>Status</th><th>Action</th></tr></thead>
                        <tbody>
                          {applications.map((a) => (
                            <tr key={a.id}>
                              <td>{a.plate_number}</td>
                              <td>{a.vehicle_type} {a.cold_chain ? "❄" : ""}</td>
                              <td className="tabular">{a.capacity_kg}</td>
                              <td>{a.status}</td>
                              <td>
                                {a.status === "pending" && (
                                  <div style={{ display: "flex", gap: 6 }}>
                                    <button className="btn-teal" style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }} onClick={() => handleApplication(a.id, "approve")}>Approve</button>
                                    <button className="btn-danger" style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }} onClick={() => handleApplication(a.id, "reject")}>Reject</button>
                                  </div>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}

              <div className="card">
                <h3 style={{ marginTop: 0 }}>Fleet Riders ({riders.length})</h3>
                <div className="table-scroll">
                  <table className="table">
                    <thead><tr><th>Rider</th><th>Vehicle</th><th>Shift</th><th>Trust</th><th>COD</th><th>Actions</th></tr></thead>
                    <tbody>
                      {riders.map((r) => (
                        <tr key={r.id}>
                          <td style={{ display: "flex", alignItems: "center", gap: 8 }}><AvatarWithPresenceDot name={r.name} online={r.on_shift} /><strong>{r.name}</strong></td>
                          <td>{r.vehicle ? `${r.vehicle.vehicle_type} (${r.vehicle.capacity_kg}kg)` : "—"}</td>
                          <td>{r.status}</td>
                          <td className="tabular">{r.trust_score.toFixed(2)}</td>
                          <td className="tabular">₹{r.current_cod} / ₹{r.cod_cap}</td>
                          <td>{canManage && <button style={{ minHeight: 32, padding: "4px 8px", fontSize: 12 }} onClick={() => forceLogout(r.user_id)}>Force Logout</button>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {canManage && (
                <div className="card">
                  <h3 style={{ marginTop: 0 }}>COD Cash Deposit Approvals ({codDeposits.filter((d) => d.status === "pending").length} pending)</h3>
                  {codDeposits.length === 0 ? (
                    <div style={{ color: "var(--muted)", fontSize: 13 }}>No COD deposits submitted yet.</div>
                  ) : (
                    <div className="table-scroll">
                      <table className="table">
                        <thead><tr><th>Rider</th><th>Amount</th><th>Note</th><th>Status</th><th>Action</th></tr></thead>
                        <tbody>
                          {codDeposits.map((d) => (
                            <tr key={d.id}>
                              <td>{riders.find((r) => r.id === d.rider_id)?.name || d.rider_id.slice(0, 8)}</td>
                              <td className="tabular">₹{d.amount}</td>
                              <td style={{ fontSize: 12 }}>{d.reference_note || "—"}</td>
                              <td>{d.status}</td>
                              <td>
                                {d.status === "pending" && (
                                  <div style={{ display: "flex", gap: 6 }}>
                                    <button className="btn-teal" style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }} onClick={() => handleCodDeposit(d.id, "approve")}>Approve &amp; Reset</button>
                                    <button className="btn-danger" style={{ minHeight: 30, padding: "4px 8px", fontSize: 11 }} onClick={() => handleCodDeposit(d.id, "reject")}>Reject</button>
                                  </div>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {section === "customers" && (
            <div className="card">
              <h3 style={{ marginTop: 0 }}>Customers ({customers.length})</h3>
              <div className="table-scroll">
                <table className="table">
                  <thead><tr><th>Name</th><th>Email</th><th>Phone</th><th>Orders</th><th>Delivered</th></tr></thead>
                  <tbody>
                    {customers.map((c) => (
                      <tr key={c.id}>
                        <td><strong>{c.full_name}</strong></td>
                        <td>{c.email}</td>
                        <td>{c.phone_masked}</td>
                        <td className="tabular">{c.order_count}</td>
                        <td className="tabular">{c.delivered_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {section === "rules" && (
            <div className="grid-12">
              <div className="card col-8" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                <h3 style={{ margin: 0 }}>Org Dispatch Mode</h3>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 10 }}>
                  {([
                    ["manual", "Manual Only", "Admin assigns every order"],
                    ["ai_suggest", "AI Suggest (HITL)", "Engine ranks; admin approves"],
                    ["ai_auto", "AI Auto-Allot", "Assigns automatically & logs"],
                  ] as const).map(([id, title, desc]) => (
                    <button
                      key={id}
                      disabled={!canManage}
                      onClick={() => updateDispatchMode(id)}
                      className="card"
                      style={{
                        flexDirection: "column",
                        alignItems: "flex-start",
                        borderColor: dispatchMode === id ? "var(--primary)" : "var(--border)",
                        background: dispatchMode === id ? "var(--primary-soft)" : "var(--surface)",
                      }}
                    >
                      <strong>{title}</strong>
                      <span style={{ fontSize: 12, color: "var(--muted)", fontWeight: 400 }}>{desc}</span>
                    </button>
                  ))}
                </div>
              </div>
              <div className="card col-4">
                <h3 style={{ marginTop: 0 }}>Dispatch Engine Info</h3>
                <div style={{ fontWeight: 700, color: "var(--primary)" }}>{modelInfo?.version || "—"}</div>
                <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>{modelInfo?.algorithm}</div>
                <div className="chip" style={{ marginTop: 8, background: "var(--secondary-soft)", color: "var(--secondary)" }}>
                  OR-Tools: {modelInfo?.ortools_available ? "Installed" : "ML-greedy fallback"}
                </div>
                {modelInfo?.warning && <div style={{ fontSize: 11, color: "var(--st-at-pickup)", marginTop: 8 }}>{modelInfo.warning}</div>}
              </div>
            </div>
          )}

          {section === "reports" && (
            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
                <h3 style={{ margin: 0 }}>Reports &amp; COD Reconciliation</h3>
                {canAudit && (
                  <button onClick={() => apiDownloadCsv("/api/v1/reports/export.csv", "dispatchlive-report.csv").catch((e) => onNotify(e.message))}>
                    <Download size={14} /> Export CSV
                  </button>
                )}
              </div>
              {reportSummary && (
                <>
                  <div className="grid-kpis" style={{ marginBottom: 14 }}>
                    <KpiTile label="Delivered" value={reportSummary.delivered_orders} />
                    <KpiTile label="Failed" value={reportSummary.failed_orders} accent="var(--st-failed)" />
                    <KpiTile label="On-Time %" value={`${reportSummary.on_time_pct}%`} accent="var(--secondary)" />
                    <KpiTile label="COD Collected" value={`₹${reportSummary.cod_reconciliation.collected}`} />
                  </div>
                  <div style={{ height: 240 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={reportSummary.deliveries_per_rider}>
                        <XAxis dataKey="rider_name" stroke="var(--muted)" fontSize={11} />
                        <Tooltip />
                        <Bar dataKey="deliveries" fill="#3f51f5" radius={[6, 6, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </>
              )}
            </div>
          )}

          {section === "audit" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <div className="card">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
                  <h3 style={{ margin: 0 }}>Allocation Decision Log ({filteredDispatchLogs.length})</h3>
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                    {["all", "ai_auto", "manual", "ai_suggested_approved", "ai_unassigned"].map((m) => (
                      <button key={m} className={logModeFilter === m ? "btn-primary" : undefined} style={{ minHeight: 32, padding: "4px 8px", fontSize: 11 }} onClick={() => setLogModeFilter(m)}>
                        {m}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="table-scroll">
                  <table className="table">
                    <thead><tr><th>Time</th><th>Order</th><th>Mode</th><th>Solver</th><th>Vehicle</th><th>Score</th><th>ETA</th><th>Reason</th></tr></thead>
                    <tbody>
                      {filteredDispatchLogs.map((l) => (
                        <tr key={l.id} style={{ cursor: "pointer" }} onClick={() => setSelectedLog(l)}>
                          <td className="tabular" style={{ fontSize: 11 }}>{new Date(l.created_at).toLocaleString()}</td>
                          <td>{l.order_id.slice(0, 8)}</td>
                          <td>{l.mode}</td>
                          <td style={{ fontSize: 11 }}>{l.solver_used || "—"}</td>
                          <td>{l.chosen_vehicle_type || "—"}</td>
                          <td className="tabular">{l.predicted_score ?? "—"}</td>
                          <td className="tabular">{l.predicted_eta_min ? `${l.predicted_eta_min}m` : "—"}</td>
                          <td style={{ fontSize: 11, color: "var(--muted)" }}>{l.reason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {canAudit && (
                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Immutable Audit Log ({auditLogs.length})</h3>
                  <div className="table-scroll">
                    <table className="table">
                      <thead><tr><th>Time</th><th>Action</th><th>Role</th><th>Resource</th><th>IP</th></tr></thead>
                      <tbody>
                        {auditLogs.slice(0, 50).map((a) => (
                          <tr key={a.id}>
                            <td className="tabular" style={{ fontSize: 11 }}>{new Date(a.created_at).toLocaleString()}</td>
                            <td><code>{a.action}</code></td>
                            <td>{a.actor_role}</td>
                            <td>{a.resource_type} {a.resource_id?.slice(0, 8)}</td>
                            <td>{a.ip_address || "—"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}
        </main>
      </div>

      {drawerOrder && (
        <div className="drawer fade-slide">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <h3 style={{ margin: 0 }}>Allot {drawerOrder.external_ref}</h3>
            <button className="btn-ghost" onClick={() => setDrawerOrder(null)}><X size={18} /></button>
          </div>
          <button className="btn-teal" style={{ width: "100%", marginBottom: 12 }} onClick={() => { runAiAutoAssign([drawerOrder.id]); setDrawerOrder(null); }}>
            <Bot size={16} /> AI / OR-Tools Auto-Allot
          </button>
          <input value={manualReason} onChange={(e) => setManualReason(e.target.value)} placeholder="Manual assignment reason" style={{ marginBottom: 10 }} />
          {riders.map((r) => (
            <div key={r.id} className="card" style={{ marginBottom: 8, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <div>
                <div style={{ fontWeight: 700, fontSize: 13 }}>{r.name}</div>
                <div style={{ fontSize: 11, color: "var(--muted)" }}>{r.vehicle?.vehicle_type || "no vehicle"} • {r.status} • COD ₹{r.current_cod}/{r.cod_cap}</div>
              </div>
              <button className="btn-primary" style={{ minHeight: 34, padding: "4px 10px", fontSize: 12 }} onClick={() => manualAssign(drawerOrder.id, r.id)}>Assign</button>
            </div>
          ))}
        </div>
      )}

      {suggestModal && (
        <div className="modal-backdrop">
          <div className="modal">
            <h3 style={{ marginTop: 0 }}>Dispatch Suggestions ({suggestModal.solver})</h3>
            {suggestModal.suggestions.map((s) => (
              <div key={s.order_id} className="card" style={{ marginBottom: 8 }}>
                <div><strong>{s.order_id.slice(0, 8)}</strong> → <strong>{s.rider_name}</strong> ({s.vehicle_type}) • Score {s.predicted_score}/100 • ETA {s.eta_minutes}m • ₹{s.estimated_cost_inr}</div>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>{s.reason}</div>
              </div>
            ))}
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 12 }}>
              <button onClick={() => setSuggestModal(null)}>Close</button>
              <button className="btn-teal" onClick={approveSuggestions} disabled={suggestModal.suggestions.length === 0}>Approve All</button>
            </div>
          </div>
        </div>
      )}

      {createOpen && (
        <div className="modal-backdrop">
          <div className="modal" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <h3 style={{ margin: 0 }}>Create Order</h3>
            <input value={newOrder.pickup_address} onChange={(e) => setNewOrder({ ...newOrder, pickup_address: e.target.value })} placeholder="Pickup address" />
            <input value={newOrder.drop_address} onChange={(e) => setNewOrder({ ...newOrder, drop_address: e.target.value })} placeholder="Drop address" />
            <input value={newOrder.customer_contact} onChange={(e) => setNewOrder({ ...newOrder, customer_contact: e.target.value })} placeholder="Customer phone" />
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              <input type="number" value={newOrder.weight_kg} onChange={(e) => setNewOrder({ ...newOrder, weight_kg: Number(e.target.value) })} placeholder="Weight kg" />
              <input type="number" value={newOrder.cod_amount} onChange={(e) => setNewOrder({ ...newOrder, cod_amount: Number(e.target.value) })} placeholder="COD ₹" />
            </div>
            <label style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
              <span>Bulky item (tempo/truck required)</span>
              <input type="checkbox" checked={newOrder.is_bulky} onChange={(e) => setNewOrder({ ...newOrder, is_bulky: e.target.checked, narrow_lane: e.target.checked ? false : newOrder.narrow_lane })} style={{ width: 18, minHeight: 18 }} />
            </label>
            <label style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
              <span>Narrow lane (2-wheeler only)</span>
              <input type="checkbox" checked={newOrder.narrow_lane} onChange={(e) => setNewOrder({ ...newOrder, narrow_lane: e.target.checked, is_bulky: e.target.checked ? false : newOrder.is_bulky })} style={{ width: 18, minHeight: 18 }} />
            </label>
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
              <button onClick={() => setCreateOpen(false)}>Cancel</button>
              <button className="btn-primary" onClick={createOrderAdmin}>Create</button>
            </div>
          </div>
        </div>
      )}

      {inviteOpen && (
        <div className="modal-backdrop">
          <div className="modal" style={{ maxWidth: 460, display: "flex", flexDirection: "column", gap: 10 }}>
            <h3 style={{ margin: 0 }}>Create Staff Invite</h3>
            <input value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)} placeholder="Staff email" />
            <select value={inviteRole} onChange={(e) => setInviteRole(e.target.value as any)}>
              <option value="dispatcher">Dispatcher</option>
              <option value="auditor">Auditor</option>
              <option value="admin">Admin</option>
            </select>
            {createdInviteToken && (
              <div className="card" style={{ background: "var(--primary-soft)", borderColor: "var(--primary)", fontSize: 12 }}>
                <div style={{ fontWeight: 700 }}>One-time invite token (share with invitee):</div>
                <code style={{ wordBreak: "break-all" }}>{createdInviteToken}</code>
              </div>
            )}
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
              <button onClick={() => setInviteOpen(false)}>Close</button>
              <button className="btn-teal" onClick={createInvite} disabled={!inviteEmail.trim()}>Generate Invite</button>
            </div>
          </div>
        </div>
      )}

      {notifOpen && (
        <div className="drawer fade-slide" style={{ width: "min(400px, 100vw)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <h3 style={{ margin: 0 }}>Notifications &amp; SOS</h3>
            <div style={{ display: "flex", gap: 6 }}>
              {unreadNotifs.length > 0 && <button style={{ minHeight: 32, padding: "4px 8px", fontSize: 11 }} onClick={onMarkAllRead}>Mark all read</button>}
              <button className="btn-ghost" onClick={() => setNotifOpen(false)}><X size={18} /></button>
            </div>
          </div>
          {notifications.map((n) => (
            <div key={n.id} className="card" style={{ marginBottom: 8, borderColor: n.event_type === "rider.sos" && n.status !== "read" ? "var(--st-failed)" : "var(--border)" }}>
              <strong style={{ fontSize: 13 }}>{n.event_type === "rider.sos" ? `🚨 SOS • ${n.payload?.rider_name}` : n.event_type}</strong>
              <div style={{ fontSize: 12, color: "var(--muted)" }}>{n.payload?.message}</div>
              {n.status !== "read" && (
                <button className="btn-danger" style={{ minHeight: 30, padding: "4px 8px", fontSize: 11, marginTop: 6 }} onClick={() => onMarkRead(n.id)}>Acknowledge</button>
              )}
            </div>
          ))}
        </div>
      )}

      {selectedLog && (
        <div className="modal-backdrop" onClick={() => setSelectedLog(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0 }}>Decision Log Detail</h3>
            <pre style={{ fontSize: 11, overflow: "auto", background: "var(--surface-alt)", padding: 12, borderRadius: 10 }}>
              {JSON.stringify(selectedLog, null, 2)}
            </pre>
            <button onClick={() => setSelectedLog(null)}>Close</button>
          </div>
        </div>
      )}
    </div>
  );
}
