import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { apiFetch, clearTokens, getAccessToken, setTokens } from "./api/client";
import { useLiveSocket } from "./api/useLiveSocket";
import {
  AppNotification,
  AppRole,
  AuditLogRecord,
  AuthUserSession,
  CustomerSummary,
  DispatchLogRecord,
  ModelInfo,
  OrderRecord,
  OrgSettings,
  ReportSummary,
  RiderApplicationRecord,
  RiderLocationRecord,
  RiderRecord,
} from "./data/types";
import { AuthPage } from "./features/AuthPage";
import { PrivacyModal } from "./ui/PrivacyModal";

const AdminApp = lazy(() => import("./features/AdminApp").then((m) => ({ default: m.AdminApp })));
const CustomerApp = lazy(() => import("./features/CustomerApp").then((m) => ({ default: m.CustomerApp })));
const RiderApp = lazy(() => import("./features/RiderApp").then((m) => ({ default: m.RiderApp })));

function mapRoleToUi(role: string): AppRole {
  if (role === "rider") return "rider";
  if (role === "customer") return "customer";
  return "admin";
}

export default function App() {
  const [dark, setDark] = useState<boolean>(() => window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false);
  const [session, setSession] = useState<AuthUserSession | null>(null);
  const [checkingSession, setCheckingSession] = useState<boolean>(() => Boolean(getAccessToken()));
  const [loadingData, setLoadingData] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [privacyOpen, setPrivacyOpen] = useState(false);

  // Live backend state (NO mock data)
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [riders, setRiders] = useState<RiderRecord[]>([]);
  const [locations, setLocations] = useState<RiderLocationRecord[]>([]);
  const [customers, setCustomers] = useState<CustomerSummary[]>([]);
  const [applications, setApplications] = useState<RiderApplicationRecord[]>([]);
  const [dispatchLogs, setDispatchLogs] = useState<DispatchLogRecord[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogRecord[]>([]);
  const [notifications, setNotifications] = useState<AppNotification[]>([]);
  const [modelInfo, setModelInfo] = useState<ModelInfo | null>(null);
  const [orgSettings, setOrgSettings] = useState<OrgSettings | null>(null);
  const [reportSummary, setReportSummary] = useState<ReportSummary | null>(null);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
  }, [dark]);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 3400);
  }, []);

  // Restore session from /api/v1/auth/me
  useEffect(() => {
    if (!getAccessToken()) {
      setCheckingSession(false);
      return;
    }
    apiFetch<AuthUserSession>("/api/v1/auth/me")
      .then((user) => setSession(user))
      .catch(() => {
        clearTokens();
        setSession(null);
      })
      .finally(() => setCheckingSession(false));
  }, []);

  const refreshAll = useCallback(async () => {
    if (!session) return;
    setLoadingData(true);
    try {
      const [ord, notif] = await Promise.all([
        apiFetch<OrderRecord[]>("/api/v1/orders"),
        apiFetch<AppNotification[]>("/api/v1/notifications"),
      ]);
      setOrders(ord);
      setNotifications(notif);

      if (session.role === "rider") {
        const rs = await apiFetch<RiderRecord[]>("/api/v1/riders");
        setRiders(rs);
      } else if (["super_admin", "admin", "dispatcher", "auditor"].includes(session.role)) {
        const tasks: Promise<void>[] = [
          apiFetch<RiderRecord[]>("/api/v1/riders").then(setRiders).catch(() => {}),
          apiFetch<CustomerSummary[]>("/api/v1/customers").then(setCustomers).catch(() => {}),
          apiFetch<ReportSummary>("/api/v1/reports/summary").then(setReportSummary).catch(() => {}),
          apiFetch<OrgSettings>("/api/v1/orgs/settings").then(setOrgSettings).catch(() => {}),
        ];
        if (["super_admin", "admin", "dispatcher"].includes(session.role)) {
          tasks.push(
            apiFetch<RiderLocationRecord[]>("/api/v1/locations/latest").then(setLocations).catch(() => {}),
            apiFetch<DispatchLogRecord[]>("/api/v1/dispatch/logs").then(setDispatchLogs).catch(() => {}),
            apiFetch<ModelInfo>("/api/v1/dispatch/model-info").then(setModelInfo).catch(() => {})
          );
        }
        if (["super_admin", "admin"].includes(session.role)) {
          tasks.push(apiFetch<RiderApplicationRecord[]>("/api/v1/riders/applications").then(setApplications).catch(() => {}));
        }
        if (["super_admin", "admin", "auditor"].includes(session.role)) {
          tasks.push(apiFetch<AuditLogRecord[]>("/api/v1/audit").then(setAuditLogs).catch(() => {}));
        }
        await Promise.all(tasks);
      }
    } catch (e: any) {
      notify(e.message || "Error loading data from server");
    } finally {
      setLoadingData(false);
    }
  }, [session, notify]);

  useEffect(() => {
    if (!session) return;
    refreshAll();
    const timer = setInterval(() => {
      apiFetch<AppNotification[]>("/api/v1/notifications").then(setNotifications).catch(() => {});
    }, 8000);
    return () => clearInterval(timer);
  }, [session, refreshAll]);

  // Real-time WebSocket updates
  useLiveSocket(Boolean(session), (msg) => {
    if (msg.type === "order_event" || msg.type === "location_update") {
      refreshAll();
    }
    if (msg.data?.type === "sos_alert") {
      notify(`🚨 SOS ALERT: ${msg.data.rider_name} — ${msg.data.message}`);
      refreshAll();
    }
  });

  function handleAuthenticated(user: AuthUserSession, accessToken: string, refreshToken: string) {
    setTokens(accessToken, refreshToken);
    setSession(user);
    notify(`Signed in as ${user.full_name} (${user.role})`);
  }

  async function handleLogout() {
    await apiFetch("/api/v1/auth/logout", { method: "POST" }).catch(() => null);
    clearTokens();
    setSession(null);
    setOrders([]);
    setRiders([]);
    setLocations([]);
    setNotifications([]);
  }

  async function handleSendSos(message: string, lat: number, lng: number): Promise<boolean> {
    try {
      const created = await apiFetch<AppNotification>("/api/v1/notifications/sos", {
        method: "POST",
        body: JSON.stringify({ message, lat, lng }),
      });
      setNotifications((prev) => [created, ...prev]);
      notify("SOS sent! Admin & dispatchers alerted with your GPS.");
      return true;
    } catch (e: any) {
      notify(e.message || "Failed to send SOS alert.");
      return false;
    }
  }

  async function handleMarkRead(id: string) {
    setNotifications((prev) => prev.map((n) => (n.id === id ? { ...n, status: "read" } : n)));
    await apiFetch(`/api/v1/notifications/${id}/read`, { method: "POST" }).catch(() => null);
  }

  async function handleMarkAllRead() {
    setNotifications((prev) => prev.map((n) => ({ ...n, status: "read" })));
    await apiFetch("/api/v1/notifications/read-all", { method: "POST" }).catch(() => null);
  }

  if (checkingSession) {
    return <div style={{ minHeight: "100dvh", display: "grid", placeItems: "center", color: "var(--muted)" }}>Checking your session...</div>;
  }

  if (!session) {
    return (
      <>
        <AuthPage dark={dark} onToggleTheme={() => setDark((d) => !d)} onAuthenticated={handleAuthenticated} />
        <button
          className="btn-ghost"
          onClick={() => setPrivacyOpen(true)}
          style={{ position: "fixed", bottom: 10, right: 12, fontSize: 11, minHeight: 28, padding: "4px 8px", color: "var(--muted)", zIndex: 50 }}
        >
          Privacy &amp; GPS Policy
        </button>
        <PrivacyModal open={privacyOpen} onClose={() => setPrivacyOpen(false)} />
      </>
    );
  }

  const uiRole = mapRoleToUi(session.role);

  return (
    <>
      <Suspense fallback={<div style={{ padding: 24, textAlign: "center", color: "var(--muted)" }}>Loading workspace…</div>}>
      {uiRole === "customer" && (
        <CustomerApp
          userName={session.full_name}
          userEmail={session.email}
          orders={orders}
          loading={loadingData}
          notifications={notifications}
          dark={dark}
          onToggleTheme={() => setDark((d) => !d)}
          onRefresh={refreshAll}
          onMarkAllRead={handleMarkAllRead}
          onNotify={notify}
          onLogout={handleLogout}
        />
      )}
      {uiRole === "rider" && (
        <RiderApp
          riderProfile={riders[0] || null}
          orders={orders}
          notifications={notifications}
          onRefresh={refreshAll}
          onSendSos={handleSendSos}
          onMarkAllRead={handleMarkAllRead}
          onNotify={notify}
          onLogout={handleLogout}
        />
      )}
      {uiRole === "admin" && (
        <AdminApp
          userName={session.full_name}
          userRole={session.role}
          orders={orders}
          riders={riders}
          locations={locations}
          customers={customers}
          applications={applications}
          dispatchLogs={dispatchLogs}
          auditLogs={auditLogs}
          notifications={notifications}
          modelInfo={modelInfo}
          orgSettings={orgSettings}
          reportSummary={reportSummary}
          dark={dark}
          onToggleTheme={() => setDark((d) => !d)}
          onRefresh={refreshAll}
          onMarkRead={handleMarkRead}
          onMarkAllRead={handleMarkAllRead}
          onNotify={notify}
          onLogout={handleLogout}
        />
      )}
      </Suspense>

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
            maxWidth: "92vw",
            textAlign: "center",
          }}
        >
          {toast}
        </div>
      )}
    </>
  );
}
