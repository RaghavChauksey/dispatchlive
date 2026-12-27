import { FormEvent, useEffect, useState } from "react";
import { ArrowRight, Eye, EyeOff, Moon, Sun, UserPlus } from "lucide-react";

export interface AuthUserSession {
  id: string;
  org_id: string;
  email: string;
  full_name: string;
  role: string;
  roles: string[];
  rider_id?: string | null;
}

interface Props {
  dark: boolean;
  onToggleTheme: () => void;
  onAuthenticated: (user: AuthUserSession, accessToken: string, refreshToken: string) => void;
}

type RegisterRole = "customer";

function getDeviceUid(): string {
  const key = "dl_device_uid";
  let uid = localStorage.getItem(key);
  if (!uid) {
    uid = `web-${Math.random().toString(36).slice(2, 10)}`;
    localStorage.setItem(key, uid);
  }
  return uid;
}

export function AuthPage({ dark, onToggleTheme, onAuthenticated }: Props) {
  const [mode, setMode] = useState<"login" | "register" | "invite">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [inviteToken, setInviteToken] = useState("");
  const [inviteFromQr, setInviteFromQr] = useState(false);
  const [showPw, setShowPw] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const qrToken = params.get("invite");
    if (qrToken && qrToken.trim()) {
      setInviteToken(qrToken.replace(/\s+/g, ""));
      setInviteFromQr(true);
      setMode("invite");
      setNotice("Invite loaded from QR code — enter your name and password below to activate your account.");
      window.history.replaceState({}, "", window.location.pathname);
    }
  }, []);

  async function handleLogin(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setLoading(true);
    try {
      const res = await fetch("/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: email.trim(),
          password,
          device_uid: getDeviceUid(),
          platform: /Mobi|Android|iPhone/i.test(navigator.userAgent) ? "mobile-web" : "web",
        }),
      });
      const data = await res.json().catch(() => ({}));

      if (res.status === 404 && (data?.detail?.code === "USER_NOT_FOUND" || String(data?.detail || "").includes("not found"))) {
        // Account does not exist in DB -> guide user straight to Register page with email pre-filled
        setMode("register");
        setNotice("No account found for that email in our database. Complete registration below to get started.");
        return;
      }

      if (!res.ok) {
        const msg = typeof data?.detail === "string" ? data.detail : data?.detail?.message || "Sign in failed. Please check your credentials.";
        setError(msg);
        return;
      }

      onAuthenticated(data.user, data.access_token, data.refresh_token);
    } catch {
      setError("Could not reach the backend server. Make sure the FastAPI server is running on port 8000.");
    } finally {
      setLoading(false);
    }
  }

  async function handleRegister(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    if (password.length < 8) {
      setError("Password must be at least 8 characters.");
      return;
    }
    setLoading(true);
    try {
      const res = await fetch("/api/v1/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: email.trim(),
          full_name: fullName.trim(),
          phone: phone.trim() || null,
          password,
          device_uid: getDeviceUid(),
          platform: /Mobi|Android|iPhone/i.test(navigator.userAgent) ? "mobile-web" : "web",
        }),
      });
      const data = await res.json().catch(() => ({}));

      if (res.status === 409) {
        setMode("login");
        setNotice("This email is already registered! Please sign in with your password.");
        return;
      }

      if (!res.ok) {
        const msg = typeof data?.detail === "string" ? data.detail : "Registration failed. Check all fields and try again.";
        setError(msg);
        return;
      }

      onAuthenticated(data.user, data.access_token, data.refresh_token);
    } catch {
      setError("Could not reach the backend server. Make sure the FastAPI server is running on port 8000.");
    } finally {
      setLoading(false);
    }
  }

  async function handleInviteRegister(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    if (password.length < 8) {
      setError("Password must be at least 8 characters.");
      return;
    }
    setLoading(true);
    try {
      const res = await fetch("/api/v1/auth/register-invite", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          invite_token: inviteToken.replace(/\s+/g, ""),
          full_name: fullName.trim(),
          phone: phone.trim() || null,
          password,
          device_uid: getDeviceUid(),
          platform: /Mobi|Android|iPhone/i.test(navigator.userAgent) ? "mobile-web" : "web",
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(typeof data?.detail === "string" ? data.detail : "Invalid or expired invite code.");
        return;
      }
      onAuthenticated(data.user, data.access_token, data.refresh_token);
    } catch {
      setError("Could not reach the backend server.");
    } finally {
      setLoading(false);
    }
  }

  const _unusedRole: RegisterRole = "customer";
  void _unusedRole;

  return (
    <div
      style={{
        minHeight: "100dvh",
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: "20px 16px calc(24px + env(safe-area-inset-bottom))",
        background:
          dark
            ? "radial-gradient(circle at top, rgba(63,81,245,0.22), transparent 55%), var(--bg)"
            : "radial-gradient(circle at top, rgba(63,81,245,0.12), transparent 55%), var(--bg)",
      }}
    >
      <div style={{ width: "min(440px, 100%)", display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <div
            style={{
              width: 36,
              height: 36,
              borderRadius: 10,
              background: "var(--primary)",
              color: "#fff",
              display: "grid",
              placeItems: "center",
              fontWeight: 800,
              fontSize: 18,
            }}
          >
            D
          </div>
          <div>
            <div style={{ fontWeight: 800, fontSize: 18, lineHeight: 1.1 }}>DispatchLive</div>
            <div style={{ fontSize: 11, color: "var(--muted)" }}>Customer • Rider • Admin</div>
          </div>
        </div>
        <button className="btn-ghost" style={{ padding: 8, minHeight: 40 }} onClick={onToggleTheme} aria-label="Toggle theme">
          {dark ? <Sun size={18} /> : <Moon size={18} />}
        </button>
      </div>

      <div className="card fade-slide" style={{ width: "min(440px, 100%)", padding: 22 }}>
        {/* Mode Tabs */}
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(3, minmax(0, 1fr))",
            gap: 4,
            padding: 4,
            borderRadius: 12,
            background: "var(--surface-alt)",
            marginBottom: 18,
          }}
        >
          <button
            type="button"
            className={mode === "login" ? "btn-primary" : "btn-ghost"}
            style={{ minHeight: 38, padding: "6px 4px", fontSize: 12 }}
            onClick={() => {
              setMode("login");
              setError(null);
              setNotice(null);
            }}
          >
            Sign In
          </button>
          <button
            type="button"
            className={mode === "register" ? "btn-primary" : "btn-ghost"}
            style={{ minHeight: 38, padding: "6px 4px", fontSize: 12 }}
            onClick={() => {
              setMode("register");
              setError(null);
              setNotice(null);
            }}
          >
            <UserPlus size={13} /> Sign Up
          </button>
          <button
            type="button"
            className={mode === "invite" ? "btn-primary" : "btn-ghost"}
            style={{ minHeight: 38, padding: "6px 4px", fontSize: 12 }}
            onClick={() => {
              setMode("invite");
              setError(null);
              setNotice(null);
            }}
          >
            Invite
          </button>
        </div>

        {notice && (
          <div
            style={{
              background: "var(--primary-soft)",
              border: "1px solid var(--primary)",
              color: "var(--text)",
              borderRadius: 12,
              padding: "10px 12px",
              fontSize: 13,
              marginBottom: 14,
              lineHeight: 1.4,
            }}
          >
            {notice}
          </div>
        )}

        {error && (
          <div
            style={{
              background: "rgba(220,38,38,0.12)",
              border: "1px solid rgba(220,38,38,0.45)",
              color: "var(--st-failed)",
              borderRadius: 12,
              padding: "10px 12px",
              fontSize: 13,
              marginBottom: 14,
            }}
          >
            {error}
          </div>
        )}

        {mode === "login" ? (
          <form onSubmit={handleLogin} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <h2 style={{ margin: "0 0 4px", fontSize: 22 }}>Welcome back</h2>
              <p style={{ margin: 0, fontSize: 13, color: "var(--muted)" }}>
                Enter your email — we&apos;ll route you by role or take you to register if you&apos;re new.
              </p>
            </div>
            <div>
              <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>Email</label>
              <input
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                style={{ marginTop: 4 }}
              />
            </div>
            <div>
              <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>Password</label>
              <div style={{ position: "relative", marginTop: 4 }}>
                <input
                  type={showPw ? "text" : "password"}
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter your password"
                  style={{ paddingRight: 44 }}
                />
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => setShowPw((v) => !v)}
                  aria-label="Toggle password visibility"
                  style={{ position: "absolute", right: 2, top: 2, minHeight: 40, padding: 8 }}
                >
                  {showPw ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
            </div>

            <button className="btn-primary" type="submit" disabled={loading} style={{ width: "100%", marginTop: 4, minHeight: 48 }}>
              {loading ? "Checking account..." : "Continue"} {!loading && <ArrowRight size={16} />}
            </button>
          </form>
        ) : mode === "invite" ? (
          <form onSubmit={handleInviteRegister} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <h2 style={{ margin: "0 0 4px", fontSize: 22 }}>Staff invite signup</h2>
              <p style={{ margin: 0, fontSize: 13, color: "var(--muted)" }}>
                {inviteFromQr
                  ? "Scanned from your admin's QR invite. Complete your details below."
                  : "Scan your admin's QR invite with your phone camera, or paste the single-use invite token."}
              </p>
            </div>
            {inviteFromQr ? (
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 8,
                  padding: "10px 12px",
                  borderRadius: 10,
                  background: "var(--secondary-soft)",
                  border: "1px solid var(--secondary)",
                  fontSize: 12,
                  fontWeight: 700,
                  color: "var(--secondary)",
                }}
              >
                <span>✓ Invite loaded from QR code</span>
                <button
                  type="button"
                  className="btn-ghost"
                  style={{ minHeight: 26, padding: "2px 6px", fontSize: 11, color: "var(--muted)" }}
                  onClick={() => {
                    setInviteFromQr(false);
                    setInviteToken("");
                  }}
                >
                  Change
                </button>
              </div>
            ) : (
              <div>
                <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>Invite token</label>
                <input
                  type="text"
                  required
                  value={inviteToken}
                  onChange={(e) => setInviteToken(e.target.value)}
                  placeholder="Scan QR or paste invite token"
                  style={{ marginTop: 4 }}
                />
              </div>
            )}
            <div>
              <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>Full name</label>
              <input type="text" required value={fullName} onChange={(e) => setFullName(e.target.value)} placeholder="e.g. Priya Sharma" style={{ marginTop: 4 }} />
            </div>
            <div>
              <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>Phone number</label>
              <input type="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+91 98450 12345" style={{ marginTop: 4 }} />
            </div>
            <div>
              <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>Password (min 8 chars)</label>
              <input type={showPw ? "text" : "password"} minLength={8} required value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Create a strong password" style={{ marginTop: 4 }} />
            </div>
            <button className="btn-primary" type="submit" disabled={loading} style={{ width: "100%", marginTop: 4, minHeight: 48 }}>
              {loading ? "Activating invite..." : "Complete Staff Registration"}
            </button>
          </form>
        ) : (
          <form onSubmit={handleRegister} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <h2 style={{ margin: "0 0 4px", fontSize: 22 }}>Create customer account</h2>
              <p style={{ margin: 0, fontSize: 13, color: "var(--muted)" }}>
                Public signup creates a <strong>customer</strong> account. Want to deliver? Apply as a rider after signing in. Staff must use an admin <strong>Invite</strong> token.
              </p>
            </div>

            <div>
              <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>Full name</label>
              <input
                type="text"
                autoComplete="name"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="e.g. Rahul Sharma"
                style={{ marginTop: 4 }}
              />
            </div>

            <div>
              <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>Email</label>
              <input
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                style={{ marginTop: 4 }}
              />
            </div>

            <div>
              <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>Phone number</label>
              <input
                type="tel"
                autoComplete="tel"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                placeholder="+91 98450 12345"
                style={{ marginTop: 4 }}
              />
            </div>

            <div>
              <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>Password (min 8 chars)</label>
              <input
                type={showPw ? "text" : "password"}
                autoComplete="new-password"
                minLength={8}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Create a strong password"
                style={{ marginTop: 4 }}
              />
            </div>

            <button className="btn-teal" type="submit" disabled={loading} style={{ width: "100%", marginTop: 4, minHeight: 48 }}>
              {loading ? "Saving account..." : "Create Customer Account"}
            </button>
          </form>
        )}
      </div>

      <p style={{ fontSize: 11, color: "var(--muted)", marginTop: 14, textAlign: "center" }}>
        Secured with bcrypt password hashing, JWT tokens &amp; role-based access control.
      </p>
    </div>
  );
}
