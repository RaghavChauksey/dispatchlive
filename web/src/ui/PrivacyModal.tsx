import { ShieldCheck, X } from "lucide-react";

interface Props {
  open: boolean;
  onClose: () => void;
}

export function PrivacyModal({ open, onClose }: Props) {
  if (!open) return null;
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" style={{ maxWidth: 520, maxHeight: "82vh", overflowY: "auto" }} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <ShieldCheck size={18} color="var(--primary)" />
            <h3 style={{ margin: 0 }}>Privacy Policy &amp; GPS Notice</h3>
          </div>
          <button className="btn-ghost" style={{ minHeight: 32, padding: 6 }} onClick={onClose}><X size={18} /></button>
        </div>
        <div style={{ fontSize: 13, lineHeight: 1.55, color: "var(--text)", display: "flex", flexDirection: "column", gap: 10 }}>
          <p style={{ margin: 0 }}>
            <strong>DispatchLive</strong> collects only the data needed to route, assign, and verify deliveries:
          </p>
          <ul style={{ margin: 0, paddingLeft: 18, display: "flex", flexDirection: "column", gap: 6 }}>
            <li><strong>Rider Location (GPS):</strong> Collected <em>only</em> while you are toggled <strong>ONLINE</strong> on shift, after explicit consent. Used for dispatch assignment, ETA, geofencing, SOS safety alerts, and live customer tracking during active deliveries.</li>
            <li><strong>Customer Visibility:</strong> Customers can see their assigned rider&apos;s live location <em>only</em> while their order is active. Access stops immediately upon delivery, failure, or cancellation.</li>
            <li><strong>Proof of Delivery:</strong> Delivery OTPs are stored hashed; uploaded delivery photos are stored in private cloud storage with short-lived presigned URLs.</li>
            <li><strong>Encryption &amp; Isolation:</strong> Phone numbers and addresses are encrypted at rest; tenant data is isolated per organisation with PostgreSQL Row-Level Security.</li>
            <li><strong>Retention:</strong> Historical rider GPS pings are purged automatically according to your organisation&apos;s retention window (default 30 days).</li>
            <li><strong>Your Rights:</strong> You can export or request deletion of your personal data anytime via the Profile screen (<code>/api/v1/privacy/export</code> and <code>DELETE /api/v1/privacy/me</code>).</li>
          </ul>
          <p style={{ margin: 0, fontSize: 12, color: "var(--muted)" }}>
            Note: In-app alerts and WebSocket updates are live. External SMS, email, and push channels are currently simulated for development.
          </p>
        </div>
        <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 14 }}>
          <button className="btn-primary" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}
