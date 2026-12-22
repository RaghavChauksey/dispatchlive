import { useEffect, useRef } from "react";
import L from "leaflet";
import { OrderRecord, RiderLocationRecord } from "../data/types";

export interface RouteOption {
  route_id: string;
  label: string;
  distance_km: number;
  eta_min: number;
  traffic_delay_min: number;
  traffic_ratio: number;
  live_traffic: boolean;
  source: string;
  polyline: [number, number][];
}

export interface TrafficHotspot {
  zone_id: string;
  label: string;
  lat: number;
  lng: number;
  avg_speed_kmh: number;
  traffic_ratio: number;
  sample_count: number;
  level: "severe" | "moderate" | "clear";
}

interface Props {
  riders: RiderLocationRecord[];
  orders?: OrderRecord[];
  height?: number;
  focusOrder?: OrderRecord | null;
  customerRiderPin?: { lat: number; lng: number } | null;
  routes?: RouteOption[];
  selectedRouteId?: string | null;
  onSelectRoute?: (routeId: string) => void;
  hotspots?: TrafficHotspot[];
  showHotspots?: boolean;
  trafficTileUrl?: string | null;
  onSelectRider?: (riderId: string) => void;
}

export function MapView({
  riders,
  orders = [],
  height = 380,
  focusOrder,
  customerRiderPin,
  routes = [],
  selectedRouteId,
  onSelectRoute,
  hotspots = [],
  showHotspots = false,
  trafficTileUrl = null,
  onSelectRider,
}: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerRef = useRef<L.LayerGroup | null>(null);
  const riderLayerRef = useRef<L.LayerGroup | null>(null);
  const riderMarkersRef = useRef<Map<string, L.CircleMarker>>(new Map());
  const tileOverlayRef = useRef<L.TileLayer | null>(null);

  useEffect(() => {
    if (!ref.current || mapRef.current) return;
    const map = L.map(ref.current, { zoomControl: true }).setView([12.9716, 77.5946], 12);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap",
      maxZoom: 18,
    }).addTo(map);
    layerRef.current = L.layerGroup().addTo(map);
    riderLayerRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
      riderMarkersRef.current.clear();
    };
  }, []);

  // Optional TomTom live traffic raster tile overlay
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (tileOverlayRef.current) {
      map.removeLayer(tileOverlayRef.current);
      tileOverlayRef.current = null;
    }
    if (showHotspots && trafficTileUrl) {
      tileOverlayRef.current = L.tileLayer(trafficTileUrl, { opacity: 0.72, maxZoom: 18 }).addTo(map);
    }
  }, [showHotspots, trafficTileUrl]);

  // Routes, hotspots, and order markers
  useEffect(() => {
    const group = layerRef.current;
    const map = mapRef.current;
    if (!group || !map) return;
    group.clearLayers();

    if (showHotspots) {
      for (const h of hotspots) {
        const color = h.level === "severe" ? "#dc2626" : h.level === "moderate" ? "#d97706" : "#16a34a";
        L.circle([h.lat, h.lng], {
          radius: 450,
          color,
          fillColor: color,
          fillOpacity: 0.24,
          weight: 2,
        })
          .bindPopup(`<b>${h.label}</b><br/>Avg ${h.avg_speed_kmh} km/h • Ratio ${h.traffic_ratio}x (${h.level})`)
          .addTo(group);
      }
    }

    if (routes.length > 0) {
      // Draw unselected alternatives underneath, selected route on top
      const ordered = [...routes].sort((a, b) => (a.route_id === selectedRouteId ? 1 : b.route_id === selectedRouteId ? -1 : 0));
      for (const rt of ordered) {
        const active = rt.route_id === selectedRouteId;
        const poly = L.polyline(rt.polyline, {
          color: active ? "#3f51f5" : "#64748b",
          weight: active ? 6 : 4,
          opacity: active ? 0.92 : 0.48,
        }).bindPopup(`<b>${rt.label}</b><br/>${rt.distance_km} km • ${rt.eta_min} min`);
        if (onSelectRoute) poly.on("click", () => onSelectRoute(rt.route_id));
        poly.addTo(group);
      }
    } else if (focusOrder) {
      L.polyline(
        [
          [focusOrder.pickup_lat, focusOrder.pickup_lng],
          [focusOrder.drop_lat, focusOrder.drop_lng],
        ],
        { color: "#3f51f5", weight: 3, dashArray: "6 6", opacity: 0.85 }
      ).addTo(group);
    }

    if (focusOrder) {
      L.circleMarker([focusOrder.pickup_lat, focusOrder.pickup_lng], { radius: 8, color: "#d97706", fillColor: "#f59e0b", fillOpacity: 0.95 })
        .bindPopup(`<b>Pickup</b><br/>${focusOrder.pickup_address}`)
        .addTo(group);
      L.circleMarker([focusOrder.drop_lat, focusOrder.drop_lng], { radius: 8, color: "#0d9488", fillColor: "#14b8a6", fillOpacity: 0.95 })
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
  }, [orders, focusOrder, customerRiderPin, routes, selectedRouteId, onSelectRoute, hotspots, showHotspots]);

  // Smoothly animated rider marker gliding (~900ms lerp between GPS updates)
  useEffect(() => {
    const group = riderLayerRef.current;
    if (!group) return;
    const seen = new Set<string>();

    for (const r of riders) {
      if (r.lat == null || r.lng == null) continue;
      seen.add(r.rider_id);
      const color = r.stale_gps_alert ? "#dc2626" : r.status === "available" ? "#16a34a" : r.status === "busy" ? "#3f51f5" : "#64748b";
      const existing = riderMarkersRef.current.get(r.rider_id);

      if (existing) {
        const start = existing.getLatLng();
        const endLat = r.lat;
        const endLng = r.lng;
        const t0 = performance.now();
        const dur = 900;
        const step = (now: number) => {
          const p = Math.min(1, (now - t0) / dur);
          existing.setLatLng([start.lat + (endLat - start.lat) * p, start.lng + (endLng - start.lng) * p]);
          if (p < 1) requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
        existing.setStyle({ color, fillColor: color });
      } else {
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
        riderMarkersRef.current.set(r.rider_id, marker);
      }
    }

    for (const [id, marker] of riderMarkersRef.current.entries()) {
      if (!seen.has(id)) {
        group.removeLayer(marker);
        riderMarkersRef.current.delete(id);
      }
    }
  }, [riders, onSelectRider]);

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
