import { useEffect, useRef } from "react";
import L from "leaflet";
import { OrderRecord, RiderLocationRecord } from "../data/types";

interface Props {
  riders: RiderLocationRecord[];
  orders?: OrderRecord[];
  height?: number;
  focusOrder?: OrderRecord | null;
  customerRiderPin?: { lat: number; lng: number } | null;
  onSelectRider?: (riderId: string) => void;
}

export function MapView({ riders, orders = [], height = 380, focusOrder, customerRiderPin, onSelectRider }: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerRef = useRef<L.LayerGroup | null>(null);

  useEffect(() => {
    if (!ref.current || mapRef.current) return;
    const map = L.map(ref.current, { zoomControl: true }).setView([12.9716, 77.5946], 12);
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

    if (focusOrder) {
      L.polyline(
        [
          [focusOrder.pickup_lat, focusOrder.pickup_lng],
          [focusOrder.drop_lat, focusOrder.drop_lng],
        ],
        { color: "#3f51f5", weight: 3, dashArray: "6 6", opacity: 0.85 }
      ).addTo(group);
      L.circleMarker([focusOrder.pickup_lat, focusOrder.pickup_lng], { radius: 8, color: "#d97706", fillColor: "#f59e0b", fillOpacity: 0.9 })
        .bindPopup(`<b>Pickup</b><br/>${focusOrder.pickup_address}`)
        .addTo(group);
      L.circleMarker([focusOrder.drop_lat, focusOrder.drop_lng], { radius: 8, color: "#0d9488", fillColor: "#14b8a6", fillOpacity: 0.9 })
        .bindPopup(`<b>Drop</b><br/>${focusOrder.drop_address}`)
        .addTo(group);
      if (customerRiderPin) {
        L.circleMarker([customerRiderPin.lat, customerRiderPin.lng], { radius: 10, color: "#3f51f5", fillColor: "#3f51f5", fillOpacity: 0.95, weight: 2 })
          .bindPopup("<b>Assigned Rider (Live)</b>")
          .addTo(group);
      }
    } else {
      for (const o of orders.filter((x) => !["DELIVERED", "CANCELLED"].includes(x.status))) {
        L.circleMarker([o.drop_lat, o.drop_lng], {
          radius: 6,
          color: o.late_alert ? "#dc2626" : "#d97706",
          fillColor: o.late_alert ? "#ef4444" : "#f59e0b",
          fillOpacity: 0.8,
          weight: 2,
        })
          .bindPopup(`<b>${o.external_ref}</b><br/>${o.status} • ETA ${o.eta_minutes}m`)
          .addTo(group);
      }
    }

    for (const r of riders) {
      if (r.lat == null || r.lng == null) continue;
      const color = r.stale_gps_alert ? "#dc2626" : r.status === "available" ? "#16a34a" : r.status === "busy" ? "#3f51f5" : "#64748b";
      const marker = L.circleMarker([r.lat, r.lng], {
        radius: 10,
        color,
        fillColor: color,
        fillOpacity: 0.9,
        weight: 2,
      }).bindPopup(
        `<b>Rider ${r.rider_id.slice(0, 6)}</b><br/>${r.status.toUpperCase()}${
          r.stale_gps_alert ? "<br/><span style='color:#dc2626'>Stale GPS (&gt;60s)</span>" : ""
        }`
      );
      if (onSelectRider) marker.on("click", () => onSelectRider(r.rider_id));
      marker.addTo(group);
    }
  }, [riders, orders, focusOrder, customerRiderPin, onSelectRider]);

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
