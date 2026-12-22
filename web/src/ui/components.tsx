import { useEffect, useRef, useState } from "react";
import { Check, ChevronRight, Star, WifiOff } from "lucide-react";
import { OrderStatus, TimelineStep } from "../data/types";

export const STATUS_META: Record<OrderStatus, { label: string; colorVar: string }> = {
  CREATED: { label: "Created", colorVar: "var(--st-created)" },
  ASSIGNED: { label: "Assigned", colorVar: "var(--st-assigned)" },
  ACCEPTED: { label: "Accepted", colorVar: "var(--st-accepted)" },
  ARRIVED_PICKUP: { label: "At pickup", colorVar: "var(--st-at-pickup)" },
  PICKED_UP: { label: "Picked up", colorVar: "var(--st-picked-up)" },
  IN_TRANSIT: { label: "In transit", colorVar: "var(--st-in-transit)" },
  ARRIVED_DROP: { label: "At drop", colorVar: "var(--st-at-drop)" },
  DELIVERED: { label: "Delivered", colorVar: "var(--st-delivered)" },
  FAILED: { label: "Failed", colorVar: "var(--st-failed)" },
  CANCELLED: { label: "Cancelled", colorVar: "var(--st-cancelled)" },
};

export function StatusChip({ status, pulse }: { status: OrderStatus; pulse?: boolean }) {
  const m = STATUS_META[status];
  return (
    <span
      className="chip"
      style={{
        color: m.colorVar,
        background: `color-mix(in srgb, ${m.colorVar} 14%, transparent)`,
        border: `1px solid color-mix(in srgb, ${m.colorVar} 40%, transparent)`,
      }}
    >
      <span
        className={pulse ? "pulse-dot" : undefined}
        style={{ width: 7, height: 7, borderRadius: 99, background: m.colorVar }}
      />
      {m.label}
    </span>
  );
}

export function KpiTile({
  label,
  value,
  delta,
  spark,
  accent = "var(--primary)",
}: {
  label: string;
  value: string | number;
  delta?: string;
  spark?: number[];
  accent?: string;
}) {
  const max = Math.max(...(spark || [1]), 1);
  return (
    <div className="card fade-slide">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <span style={{ fontSize: 12, color: "var(--muted)", fontWeight: 600 }}>{label}</span>
        {delta && <span style={{ fontSize: 11, fontWeight: 700, color: "var(--secondary)" }}>{delta}</span>}
      </div>
      <div className="tabular" style={{ fontSize: 28, fontWeight: 800, marginTop: 6 }}>
        {value}
      </div>
      {spark && (
        <div style={{ display: "flex", alignItems: "end", gap: 3, height: 22, marginTop: 8 }}>
          {spark.map((v, i) => (
            <div
              key={i}
              style={{
                flex: 1,
                borderRadius: 3,
                height: `${Math.max(18, (v / max) * 100)}%`,
                background: i === spark.length - 1 ? accent : `color-mix(in srgb, ${accent} 32%, transparent)`,
              }}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export function OrderTimeline({ steps, current }: { steps: TimelineStep[]; current: OrderStatus }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      {steps.map((s, idx) => {
        const isCurrent = s.to_status === current && current !== "DELIVERED";
        const color = STATUS_META[s.to_status]?.colorVar || "var(--st-created)";
        return (
          <div key={`${s.to_status}-${idx}`} style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center" }}>
              <div
                className={isCurrent ? "pulse-dot" : undefined}
                style={{
                  width: 22,
                  height: 22,
                  borderRadius: 99,
                  background: color,
                  color: "#fff",
                  display: "grid",
                  placeItems: "center",
                }}
              >
                <Check size={12} />
              </div>
              {idx < steps.length - 1 && <div style={{ width: 2, height: 18, background: "var(--border)" }} />}
            </div>
            <div style={{ flex: 1 }}>
              <div style={{ fontSize: 13, fontWeight: 600 }}>{STATUS_META[s.to_status]?.label || s.to_status}</div>
              {s.reason && <div style={{ fontSize: 11, color: "var(--muted)" }}>{s.reason}</div>}
              <div className="tabular" style={{ fontSize: 11, color: "var(--muted)" }}>
                {new Date(s.created_at).toLocaleString()}
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function SwipeToConfirmButton({
  label,
  onConfirm,
  disabled,
  color = "var(--secondary)",
}: {
  label: string;
  onConfirm: () => void;
  disabled?: boolean;
  color?: string;
}) {
  const [progress, setProgress] = useState(0);
  const trackRef = useRef<HTMLDivElement | null>(null);
  const dragging = useRef(false);

  function finish() {
    dragging.current = false;
    if (progress >= 0.78 && !disabled) {
      if (navigator.vibrate) navigator.vibrate(25);
      onConfirm();
    }
    setProgress(0);
  }

  return (
    <div
      ref={trackRef}
      style={{
        position: "relative",
        height: 54,
        borderRadius: 999,
        background: `color-mix(in srgb, ${color} 18%, var(--surface-alt))`,
        border: `1px solid color-mix(in srgb, ${color} 45%, transparent)`,
        overflow: "hidden",
        userSelect: "none",
        opacity: disabled ? 0.45 : 1,
        touchAction: "none",
      }}
      onPointerMove={(e) => {
        if (!dragging.current || disabled || !trackRef.current) return;
        const rect = trackRef.current.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left - 24) / (rect.width - 52)));
        setProgress(ratio);
      }}
      onPointerUp={finish}
      onPointerCancel={finish}
      onPointerLeave={() => dragging.current && finish()}
    >
      <div
        style={{
          position: "absolute",
          inset: 0,
          display: "grid",
          placeItems: "center",
          fontWeight: 700,
          fontSize: 14,
          color: "var(--text)",
        }}
      >
        {label}
      </div>
      <button
        type="button"
        disabled={disabled}
        onPointerDown={() => {
          if (!disabled) dragging.current = true;
        }}
        onClick={() => {
          if (!disabled && progress < 0.1) onConfirm();
        }}
        aria-label={label}
        style={{
          position: "absolute",
          left: `calc(${progress * 100}% - ${progress * 48}px + 3px)`,
          top: 3,
          width: 46,
          height: 46,
          minHeight: 46,
          borderRadius: 999,
          background: color,
          borderColor: color,
          color: "#fff",
          padding: 0,
        }}
      >
        <ChevronRight size={22} />
      </button>
    </div>
  );
}

export function CountdownRing({ seconds, total = 30, onExpire }: { seconds: number; total?: number; onExpire?: () => void }) {
  const [left, setLeft] = useState(seconds);
  useEffect(() => {
    setLeft(seconds);
  }, [seconds]);
  useEffect(() => {
    if (left <= 0) {
      onExpire?.();
      return;
    }
    const t = setTimeout(() => setLeft((s) => s - 1), 1000);
    return () => clearTimeout(t);
  }, [left, onExpire]);

  const r = 34;
  const c = 2 * Math.PI * r;
  const offset = c * (1 - left / total);
  const stroke = left <= 8 ? "var(--st-failed)" : "var(--primary)";
  return (
    <div style={{ position: "relative", width: 84, height: 84, display: "grid", placeItems: "center" }}>
      <svg width={84} height={84} style={{ transform: "rotate(-90deg)" }}>
        <circle cx={42} cy={42} r={r} fill="none" stroke="var(--border)" strokeWidth={6} />
        <circle cx={42} cy={42} r={r} fill="none" stroke={stroke} strokeWidth={6} strokeDasharray={c} strokeDashoffset={offset} strokeLinecap="round" />
      </svg>
      <span className="tabular" style={{ position: "absolute", fontSize: 20, fontWeight: 800 }}>
        {left}s
      </span>
    </div>
  );
}

export function LocationSharingPill({ active }: { active: boolean }) {
  return (
    <span
      className="chip"
      style={{
        background: active ? "var(--secondary-soft)" : "var(--surface-alt)",
        color: active ? "var(--secondary)" : "var(--muted)",
        border: `1px solid ${active ? "var(--secondary)" : "var(--border)"}`,
      }}
    >
      <span
        className={active ? "pulse-dot" : undefined}
        style={{ width: 8, height: 8, borderRadius: 99, background: active ? "var(--secondary)" : "var(--muted)" }}
      />
      {active ? "Location sharing is ON" : "Location sharing OFF"}
    </span>
  );
}

export function OfflineBanner({ queuedCount = 0 }: { queuedCount?: number }) {
  return (
    <div
      style={{
        background: "rgba(217,119,6,0.16)",
        border: "1px solid rgba(217,119,6,0.45)",
        color: "var(--st-at-pickup)",
        borderRadius: 12,
        padding: "8px 12px",
        fontSize: 12,
        fontWeight: 600,
        display: "flex",
        alignItems: "center",
        gap: 8,
      }}
    >
      <WifiOff size={14} /> Offline mode — {queuedCount} action(s) queued &amp; will sync automatically
    </div>
  );
}

export function RatingStars({ value, onChange }: { value: number; onChange?: (n: number) => void }) {
  return (
    <div style={{ display: "inline-flex", gap: 4 }}>
      {[1, 2, 3, 4, 5].map((n) => (
        <button
          key={n}
          type="button"
          className="btn-ghost"
          style={{ padding: 2, minHeight: 32 }}
          onClick={() => onChange?.(n)}
          aria-label={`Rate ${n} stars`}
        >
          <Star size={18} fill={n <= value ? "#f59e0b" : "none"} color={n <= value ? "#f59e0b" : "var(--muted)"} />
        </button>
      ))}
    </div>
  );
}

export function AvatarWithPresenceDot({ name, online }: { name: string; online: boolean }) {
  const initials = name
    .split(" ")
    .map((p) => p[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();
  return (
    <div style={{ position: "relative", width: 40, height: 40, flexShrink: 0 }}>
      <div
        style={{
          width: 40,
          height: 40,
          borderRadius: 99,
          background: "var(--primary-soft)",
          color: "var(--primary)",
          display: "grid",
          placeItems: "center",
          fontWeight: 800,
          fontSize: 13,
        }}
      >
        {initials}
      </div>
      <span
        style={{
          position: "absolute",
          right: 0,
          bottom: 0,
          width: 11,
          height: 11,
          borderRadius: 99,
          border: "2px solid var(--surface)",
          background: online ? "var(--st-delivered)" : "var(--st-cancelled)",
        }}
      />
    </div>
  );
}

export function EmptyState({ title, subtitle, action }: { title: string; subtitle: string; action?: React.ReactNode }) {
  return (
    <div className="card" style={{ textAlign: "center", padding: 32 }}>
      <div style={{ fontSize: 34, marginBottom: 8 }}>📦</div>
      <div style={{ fontWeight: 700, fontSize: 16 }}>{title}</div>
      <div style={{ color: "var(--muted)", fontSize: 13, marginTop: 4 }}>{subtitle}</div>
      {action && <div style={{ marginTop: 14 }}>{action}</div>}
    </div>
  );
}

export function SkeletonLoader({ rows = 3 }: { rows?: number }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="skeleton" style={{ height: 54 }} />
      ))}
    </div>
  );
}
