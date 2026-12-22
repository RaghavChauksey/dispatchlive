import { useEffect, useState } from "react";
import { DEFAULT_MODEL_INFO, INITIAL_LOGS, INITIAL_ORDERS, INITIAL_RIDERS } from "./data/mockData";
import { AppNotification, AppRole, DispatchDecisionLogEntry, DispatchMode, OrderItem, OrderStatus, RiderInfo } from "./data/types";
import { AdminApp } from "./features/AdminApp";
import { AuthPage, AuthUserSession } from "./features/AuthPage";
import { CustomerApp } from "./features/CustomerApp";
import { RiderApp } from "./features/RiderApp";

function mapRoleToUi(role: string): AppRole {
  if (role === "rider") return "rider";
  if (role === "customer") return "customer";
  return "admin"; // super_admin, admin, dispatcher, auditor
}

function scoreRiderLocal(rider: RiderInfo, order: OrderItem): { score: number; eta: number; rejected: string[] } {
  const rejected: string[] = [];
  if (!rider.onShift) rejected.push("Rider is off shift");
  if (order.tempControl && !rider.coldChain) rejected.push("No cold storage");
  if (order.fragile && rider.trustScore < 0.75) rejected.push("Trust score < 0.75 for fragile order");
  if (order.weightKg > rider.capacityKg) rejected.push(`Too heavy (max ${rider.capacityKg} kg)`);
  if (order.codAmount > 0 && rider.codHeld + order.codAmount > rider.codCap) rejected.push("COD cap reached");
  if (rider.shiftHoursLeft < 0.8) rejected.push("Shift ending soon");
  if (rejected.length > 0) return { score: -1, eta: 999, rejected };

  const dLat = (rider.lat - order.pickupLat) * 111;
  const dLng = (rider.lng - order.pickupLng) * 108;
  const distKm = Math.sqrt(dLat * dLat + dLng * dLng);
  const eta = Math.max(8, Math.round((distKm + order.distanceKm) * 2.9 + 5));
  const score = Math.max(
    10,
    Math.min(
      99.5,
      86 - distKm * 3.2 - rider.activeOrders * 6 + (rider.trustScore - 0.75) * 32 + (order.tempControl && rider.coldChain ? 7 : 0)
    )
  );
  return { score: Number(score.toFixed(1)), eta, rejected: [] };
}

export default function App() {
  const [dark, setDark] = useState<boolean>(() => window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false);
  const [session, setSession] = useState<AuthUserSession | null>(null);
  const [checkingSession, setCheckingSession] = useState<boolean>(() => Boolean(localStorage.getItem("dl_access_token")));
  const [orders, setOrders] = useState<OrderItem[]>(INITIAL_ORDERS);
  const [riders, setRiders] = useState<RiderInfo[]>(INITIAL_RIDERS);
  const [logs, setLogs] = useState<DispatchDecisionLogEntry[]>(INITIAL_LOGS);
  const [notifications, setNotifications] = useState<AppNotification[]>([]);
  const [dispatchMode, setDispatchMode] = useState<DispatchMode>("ai_suggest");
  const [toast, setToast] = useState<string | null>(null);

  async function refreshNotifications() {
    const token = localStorage.getItem("dl_access_token");
    if (!token) return;
    try {
      const res = await fetch("/api/v1/notifications", { headers: { Authorization: `Bearer ${token}` } });
      if (res.ok) {
        const data = (await res.json()) as AppNotification[];
        setNotifications(data);
      }
    } catch {
      // ignore transient network errors
    }
  }

  useEffect(() => {
    if (!session) {
      setNotifications([]);
      return;
    }
    refreshNotifications();
    const timer = setInterval(refreshNotifications, 5000);
    return () => clearInterval(timer);
  }, [session]);

  async function handleSendSos(message: string, lat: number, lng: number): Promise<boolean> {
    const token = localStorage.getItem("dl_access_token");
    if (!token) {
      notify("Not authenticated — please sign in again.");
      return false;
    }
    try {
      const res = await fetch("/api/v1/notifications/sos", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ message, lat, lng }),
      });
      if (!res.ok) {
        notify("Failed to send SOS alert. Please call emergency support.");
        return false;
      }
      const created = (await res.json()) as AppNotification;
      setNotifications((prev) => [created, ...prev]);
      notify("SOS sent! Admin & dispatchers alerted with your GPS.");
      return true;
    } catch {
      notify("Network error — could not send SOS alert.");
      return false;
    }
  }

  async function handleMarkRead(id: string) {
    const token = localStorage.getItem("dl_access_token");
    setNotifications((prev) => prev.map((n) => (n.id === id ? { ...n, status: "read" } : n)));
    if (token) {
      await fetch(`/api/v1/notifications/${id}/read`, { method: "POST", headers: { Authorization: `Bearer ${token}` } }).catch(() => null);
    }
  }

  async function handleMarkAllRead() {
    const token = localStorage.getItem("dl_access_token");
    setNotifications((prev) => prev.map((n) => ({ ...n, status: "read" })));
    if (token) {
      await fetch("/api/v1/notifications/read-all", { method: "POST", headers: { Authorization: `Bearer ${token}` } }).catch(() => null);
    }
  }

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
  }, [dark]);

  // Restore active JWT session from database-backed /api/v1/auth/me
  useEffect(() => {
    const token = localStorage.getItem("dl_access_token");
    if (!token) {
      setCheckingSession(false);
      return;
    }
    fetch("/api/v1/auth/me", { headers: { Authorization: `Bearer ${token}` } })
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error("invalid"))))
      .then((user: AuthUserSession) => setSession(user))
      .catch(() => {
        localStorage.removeItem("dl_access_token");
        localStorage.removeItem("dl_refresh_token");
        setSession(null);
      })
      .finally(() => setCheckingSession(false));
  }, []);

  function notify(msg: string) {
    setToast(msg);
    setTimeout(() => setToast(null), 3200);
  }

  function handleAuthenticated(user: AuthUserSession, accessToken: string, refreshToken: string) {
    localStorage.setItem("dl_access_token", accessToken);
    localStorage.setItem("dl_refresh_token", refreshToken);
    setSession(user);
    notify(`Signed in as ${user.full_name} (${user.role})`);
  }

  async function handleLogout() {
    const token = localStorage.getItem("dl_access_token");
    if (token) {
      await fetch("/api/v1/auth/logout", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      }).catch(() => null);
    }
    localStorage.removeItem("dl_access_token");
    localStorage.removeItem("dl_refresh_token");
    setSession(null);
  }

  function handleManualAssign(orderId: string, riderId: string, reason: string) {
    const rider = riders.find((r) => r.id === riderId);
    const order = orders.find((o) => o.id === orderId);
    if (!rider || !order) return;
    const now = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

    setOrders((prev) =>
      prev.map((o) =>
        o.id === orderId
          ? {
              ...o,
              status: "ASSIGNED",
              assignedRiderId: rider.id,
              assignedRiderName: rider.name,
              timeline: [...o.timeline, { status: "ASSIGNED", label: `Manually allotted to ${rider.name}`, timestamp: now }],
            }
          : o
      )
    );
    setRiders((prev) => prev.map((r) => (r.id === rider.id ? { ...r, activeOrders: r.activeOrders + 1, status: "busy" } : r)));
    setLogs((prev) => [
      {
        id: `log-${Date.now()}`,
        order_id: order.id,
        order_ref: order.ref,
        rider_id: rider.id,
        rider_name: rider.name,
        mode: "manual",
        model_version: null,
        predicted_score: null,
        predicted_eta_min: order.etaMinutes,
        reason,
        decided_by: `${session?.full_name || "Admin"} (manual)`,
        created_at: new Date().toISOString().slice(0, 19).replace("T", " "),
      },
      ...prev,
    ]);
    notify(`Manually allotted ${order.ref} to ${rider.name} (logged).`);
  }

  function handleAiAutoAssign(targetIds?: string[]) {
    const pending = orders.filter((o) => o.status === "CREATED" && (!targetIds || targetIds.includes(o.id)));
    if (pending.length === 0) return;

    const now = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const nextOrders = [...orders];
    const nextRiders = riders.map((r) => ({ ...r }));
    const newLogs: DispatchDecisionLogEntry[] = [];
    let assignedCount = 0;

    for (const ord of pending) {
      const evaluated = nextRiders.map((r) => ({ rider: r, ...scoreRiderLocal(r, ord) }));
      const eligible = evaluated.filter((e) => e.rejected.length === 0).sort((a, b) => b.score - a.score);
      const rejected = evaluated
        .filter((e) => e.rejected.length > 0)
        .map((e) => ({ rider_id: e.rider.id, rider_name: e.rider.name, reasons: e.rejected }));

      if (eligible.length > 0) {
        const best = eligible[0];
        const oIdx = nextOrders.findIndex((o) => o.id === ord.id);
        nextOrders[oIdx] = {
          ...nextOrders[oIdx],
          status: "ASSIGNED",
          assignedRiderId: best.rider.id,
          assignedRiderName: best.rider.name,
          etaMinutes: best.eta,
          timeline: [...nextOrders[oIdx].timeline, { status: "ASSIGNED", label: `AI Auto-Allotted to ${best.rider.name} (${best.score}/100)`, timestamp: now }],
        };
        best.rider.activeOrders += 1;
        best.rider.status = "busy";
        assignedCount += 1;
        newLogs.push({
          id: `log-ai-${Date.now()}-${ord.id}`,
          order_id: ord.id,
          order_ref: ord.ref,
          rider_id: best.rider.id,
          rider_name: best.rider.name,
          mode: "ai_auto",
          model_version: DEFAULT_MODEL_INFO.version,
          predicted_score: best.score,
          predicted_eta_min: best.eta,
          reason: `AI score ${best.score}/100; ETA ~${best.eta}m; trust ${best.rider.trustScore.toFixed(2)}${ord.tempControl ? "; cold-chain matched" : ""}`,
          decided_by: `AI Auto-Dispatch (${DEFAULT_MODEL_INFO.version})`,
          rejected_riders: rejected,
          created_at: new Date().toISOString().slice(0, 19).replace("T", " "),
        });
      } else {
        newLogs.push({
          id: `log-un-${Date.now()}-${ord.id}`,
          order_id: ord.id,
          order_ref: ord.ref,
          rider_id: null,
          rider_name: null,
          mode: "ai_unassigned",
          model_version: DEFAULT_MODEL_INFO.version,
          predicted_score: null,
          predicted_eta_min: null,
          reason: "No eligible riders passed operational constraints",
          decided_by: "AI Auto-Dispatch",
          rejected_riders: rejected,
          created_at: new Date().toISOString().slice(0, 19).replace("T", " "),
        });
      }
    }

    setOrders(nextOrders);
    setRiders(nextRiders);
    setLogs((prev) => [...newLogs, ...prev]);
    notify(`AI Auto-Allotted ${assignedCount}/${pending.length} order(s) and wrote decision log.`);
  }

  function handleCreateOrder(newOrder: OrderItem) {
    setOrders((prev) => [newOrder, ...prev]);
    notify(`Created ${newOrder.ref} (${dispatchMode === "ai_auto" ? "AI auto-dispatching..." : "awaiting dispatch"}).`);
    if (dispatchMode === "ai_auto") {
      setTimeout(() => handleAiAutoAssign([newOrder.id]), 250);
    }
  }

  function handleAdvanceOrder(orderId: string, next: OrderStatus, note?: string) {
    const now = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    setOrders((prev) =>
      prev.map((o) =>
        o.id === orderId
          ? {
              ...o,
              status: next,
              assignedRiderId: o.assignedRiderId || riders[0].id,
              assignedRiderName: o.assignedRiderName || riders[0].name,
              timeline: [...o.timeline, { status: next, label: note || `Status updated to ${next}`, timestamp: now }],
            }
          : o
      )
    );
    notify(`Order updated to ${next}`);
  }

  if (checkingSession) {
    return (
      <div style={{ minHeight: "100dvh", display: "grid", placeItems: "center", color: "var(--muted)", fontSize: 14 }}>
        Checking your session...
      </div>
    );
  }

  if (!session) {
    return (
      <AuthPage
        dark={dark}
        onToggleTheme={() => setDark((d) => !d)}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  const role = mapRoleToUi(session.role);

  return (
    <>
      {role === "customer" && (
        <CustomerApp
          userName={session.full_name}
          userEmail={session.email}
          orders={orders}
          riders={riders}
          notifications={notifications}
          dark={dark}
          onToggleTheme={() => setDark((d) => !d)}
          onMarkAllRead={handleMarkAllRead}
          onLogout={handleLogout}
          onCreateOrder={handleCreateOrder}
        />
      )}
      {role === "rider" && (
        <RiderApp
          rider={{ ...riders[0], name: session.full_name }}
          orders={orders}
          notifications={notifications}
          onToggleShift={(on) => setRiders((prev) => prev.map((r, i) => (i === 0 ? { ...r, onShift: on, status: on ? "available" : "offline" } : r)))}
          onAdvanceOrder={handleAdvanceOrder}
          onSendSos={handleSendSos}
          onMarkAllRead={handleMarkAllRead}
          onLogout={handleLogout}
        />
      )}
      {role === "admin" && (
        <AdminApp
          userName={session.full_name}
          userRole={session.role}
          orders={orders}
          riders={riders}
          logs={logs}
          notifications={notifications}
          modelInfo={DEFAULT_MODEL_INFO}
          dispatchMode={dispatchMode}
          dark={dark}
          onToggleTheme={() => setDark((d) => !d)}
          onLogout={handleLogout}
          onMarkRead={handleMarkRead}
          onMarkAllRead={handleMarkAllRead}
          onChangeDispatchMode={(m) => {
            setDispatchMode(m);
            notify(`Dispatch mode changed to ${m}`);
          }}
          onManualAssign={handleManualAssign}
          onAiAutoAssign={handleAiAutoAssign}
          onForceLogout={(rid) => {
            setRiders((prev) => prev.map((r) => (r.id === rid ? { ...r, onShift: false, status: "offline" } : r)));
            notify("Remote logout executed for rider device.");
          }}
        />
      )}

      {toast && (
        <div
          className="fade-slide"
          style={{
            position: "fixed",
            left: "50%",
            bottom: 84,
            transform: "translateX(-50%)",
            background: "var(--text)",
            color: "var(--surface)",
            padding: "10px 18px",
            borderRadius: 999,
            fontSize: 13,
            fontWeight: 600,
            zIndex: 140,
            boxShadow: "0 10px 28px rgba(0,0,0,0.25)",
          }}
        >
          {toast}
        </div>
      )}
    </>
  );
}
