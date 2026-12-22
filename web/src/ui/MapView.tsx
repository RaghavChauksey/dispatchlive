import { useEffect, useRef } from "react";
import L from "leaflet";
import { OrderItem, RiderInfo } from "../data/types";

interface Props {
  riders: RiderInfo[];
  orders?: OrderItem[];
  height?: number;
  focusOrder?: OrderItem | null;
  onSelectRider?: (r: RiderInfo) => void;
  showTraffic?: boolean;
}

export function MapView({ riders, orders = [], height = 380, focusOrder, onSelectRider, showTraffic }: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerRef = useRef<L.LayerGroup | null>(null);

  useEffect(() => {
    if (!ref.current || mapRef.current) return;
    const map = L.map(ref.current, { zoomControl: true }).setView([12.9665, 77.6195], 12);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap",
      maxZoom: 18,
    }).addTo(map);
    layerRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    const group = layerRef.current;
    if (!group) return;
    group.clearLayers();

    if (showTraffic) {
      L.polyline(
        [
          [12.9718, 77.6412],
          [12.9688, 77.6200],
          [12.9665, 77.6033],
        ],
        { color: "#ea580c", weight: 7, opacity: 0.45, dashArray: "8 6" }
      ).addTo(group);
    }

    if (focusOrder) {
      L.polyline(
        [
          [focusOrder.pickupLat, focusOrder.pickupLng],
          [focusOrder.dropLat, focusOrder.dropLng],
        ],
        { color: "#3f51f5", weight: 4, opacity: 0.85 }
      ).addTo(group);
      L.circleMarker([focusOrder.pickupLat, focusOrder.pickupLng], { radius: 8, color: "#d97706", fillColor: "#f59e0b", fillOpacity: 0.9 })
        .bindPopup(`<b>Pickup</b><br/>${focusOrder.pickup}`)
        .addTo(group);
      L.circleMarker([focusOrder.dropLat, focusOrder.dropLng], { radius: 8, color: "#0d9488", fillColor: "#14b8a6", fillOpacity: 0.9 })
        .bindPopup(`<b>Drop</b><br/>${focusOrder.drop}`)
        .addTo(group);
    } else {
      for (const o of orders.filter((x) => !["DELIVERED", "CANCELLED"].includes(x.status))) {
        L.circleMarker([o.dropLat, o.dropLng], {
          radius: 6,
          color: o.lateAlert ? "#dc2626" : "#d97706",
          fillColor: o.lateAlert ? "#ef4444" : "#f59e0b",
          fillOpacity: 0.8,
          weight: 2,
        })
          .bindPopup(`<b>${o.ref}</b><br/>${o.status} • ETA ${o.etaMinutes}m`)
          .addTo(group);
      }
    }

    for (const r of riders) {
      const color = r.staleGps ? "#dc2626" : r.status === "available" ? "#16a34a" : r.status === "busy" ? "#3f51f5" : "#64748b";
      const marker = L.circleMarker([r.lat, r.lng], {
        radius: 10,
        color,
        fillColor: color,
        fillOpacity: 0.9,
        weight: 2,
      }).bindPopup(
        `<b>${r.vehicleIcon} ${r.name}</b><br/>${r.status.toUpperCase()} • ${r.plate}<br/>Battery: ${r.batteryPct}%${
          r.staleGps ? "<br/><span style='color:#dc2626'>Stale GPS (&gt;60s)</span>" : ""
        }`
      );
      if (onSelectRider) marker.on("click", () => onSelectRider(r));
      marker.addTo(group);
    }
  }, [riders, orders, focusOrder, showTraffic, onSelectRider]);

  return (
    <div
      ref={ref}
      style={{
        width: "100%",
        height,
        borderRadius: "var(--radius-card)",
        border: "1px solid var(--border)",
        overflow: "hidden",
      }}
    />
  );
}
