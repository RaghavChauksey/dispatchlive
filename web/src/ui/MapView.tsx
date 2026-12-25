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

export interface TrafficIncident {
  id: string;
  lat: number;
  lng: number;
  description: string;
  from_road?: string | null;
  to_road?: string | null;
  severity: "major" | "moderate" | "minor";
  delay_min: number;
  icon_category?: number;
}

export const RIDER_COLORS = [
  "#2563eb", // blue
  "#e11d48", // rose
  "#059669", // emerald
  "#d97706", // amber
  "#7c3aed", // violet
  "#0891b2", // cyan
  "#ea580c", // orange
  "#c026d3", // fuchsia
  "#65a30d", // lime
  "#0d9488", // teal
  "#4f46e5", // indigo
  "#be123c", // crimson
];

export function getRiderColor(riderId: string | null | undefined, riderIds: string[] = []): string {
  if (!riderId) return "#64748b";
  const idx = riderIds.indexOf(riderId);
  if (idx >= 0) return RIDER_COLORS[idx % RIDER_COLORS.length];
  let hash = 0;
  for (let i = 0; i < riderId.length; i++) hash = (hash * 31 + riderId.charCodeAt(i)) >>> 0;
  return RIDER_COLORS[hash % RIDER_COLORS.length];
}

function routeSourceLabel(rt: { source?: string; live_traffic?: boolean }): string {
  if (rt.live_traffic || rt.source === "tomtom-live") return "TomTom live traffic";
  if (rt.source === "osrm-estimated") return "OSRM free-flow (no live traffic)";
  return "Estimated fallback";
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
  incidents?: TrafficIncident[];
  showHotspots?: boolean;
  trafficTileUrl?: string | null;
  riderIds?: string[];
  selectedRiderId?: string | null;
  riderNames?: Record<string, string>;
  onSelectRider?: (riderId: string) => void;
  onSelectOrder?: (order: OrderRecord) => void;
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
  incidents = [],
  showHotspots = false,
  trafficTileUrl = null,
  riderIds,
  selectedRiderId = null,
  riderNames = {},
  onSelectRider,
  onSelectOrder,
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
      for (const inc of incidents) {
        const color = inc.severity === "major" ? "#b91c1c" : inc.severity === "moderate" ? "#d97706" : "#ca8a04";
        L.circleMarker([inc.lat, inc.lng], {
          radius: 7,
          color: "#ffffff",
          fillColor: color,
          fillOpacity: 0.95,
          weight: 2,
        })
          .bindPopup(
            `<b>⚠ ${inc.description}</b><br/>` +
              `${inc.from_road ? `${inc.from_road}${inc.to_road ? ` → ${inc.to_road}` : ""}<br/>` : ""}` +
              `Severity: ${inc.severity.toUpperCase()}${inc.delay_min > 0 ? ` • +${inc.delay_min} min delay` : ""}`
          )
          .addTo(group);
      }
    }

    const stableIds = riderIds && riderIds.length > 0 ? riderIds : riders.map((r) => r.rider_id).sort();

    if (routes.length > 0) {
      // Draw unselected alternatives underneath, selected route on top
      const ordered = [...routes].sort((a, b) => (a.route_id === selectedRouteId ? 1 : b.route_id === selectedRouteId ? -1 : 0));
      let activeBounds: L.LatLngBounds | null = null;
      const focusColor = focusOrder?.assigned_rider_id ? getRiderColor(focusOrder.assigned_rider_id, stableIds) : "#3f51f5";
      for (const rt of ordered) {
        if (!rt.polyline || rt.polyline.length < 2) continue;
        const active = rt.route_id === selectedRouteId;
        if (active) {
          // White casing keeps colored fastest path legible against map streets
          L.polyline(rt.polyline, { color: "#ffffff", weight: 9, opacity: 0.9 }).addTo(group);
        }
        const poly = L.polyline(rt.polyline, {
          color: active ? focusColor : "#64748b",
          weight: active ? 5 : 4,
          opacity: active ? 0.95 : 0.48,
        }).bindPopup(`<b>${rt.label || "Fastest"}</b><br/>${rt.distance_km} km • ${rt.eta_min} min<br/><i>${routeSourceLabel(rt)}</i>`);
        if (onSelectRoute) poly.on("click", () => onSelectRoute(rt.route_id));
        poly.addTo(group);
        if (active) activeBounds = poly.getBounds();
      }
      if (activeBounds && activeBounds.isValid()) {
        map.fitBounds(activeBounds, { padding: [40, 40], maxZoom: 15 });
      }
    } else if (focusOrder) {
      const focusColor = focusOrder.assigned_rider_id ? getRiderColor(focusOrder.assigned_rider_id, stableIds) : "#3f51f5";
      const line = L.polyline(
        [
          [focusOrder.pickup_lat, focusOrder.pickup_lng],
          [focusOrder.drop_lat, focusOrder.drop_lng],
        ],
        { color: focusColor, weight: 4, dashArray: "6 6", opacity: 0.9 }
      ).addTo(group);
      if (line.getBounds().isValid()) {
        map.fitBounds(line.getBounds(), { padding: [40, 40], maxZoom: 15 });
      }
    }

    if (focusOrder) {
      const focusColor = focusOrder.assigned_rider_id ? getRiderColor(focusOrder.assigned_rider_id, stableIds) : "#3f51f5";
      L.circleMarker([focusOrder.pickup_lat, focusOrder.pickup_lng], { radius: 8, color: "#111827", fillColor: "#f59e0b", fillOpacity: 0.95, weight: 2 })
        .bindPopup(`<b>Pickup</b><br/>${focusOrder.pickup_address}`)
        .addTo(group);
      L.circleMarker([focusOrder.drop_lat, focusOrder.drop_lng], { radius: 8, color: "#111827", fillColor: "#14b8a6", fillOpacity: 0.95, weight: 2 })
        .bindPopup(`<b>Drop</b><br/>${focusOrder.drop_address}`)
        .addTo(group);
      if (customerRiderPin) {
        L.circleMarker([customerRiderPin.lat, customerRiderPin.lng], { radius: 10, color: "#ffffff", fillColor: focusColor, fillOpacity: 0.98, weight: 3 })
          .bindPopup("<b>Assigned Rider (Live)</b>")
          .addTo(group);
      }
    } else {
      const activeOrders = orders.filter((x) => !["DELIVERED", "CANCELLED"].includes(x.status));
      for (const o of activeOrders) {
        const rColor = getRiderColor(o.assigned_rider_id, stableIds);
        const isHighlighted = !selectedRiderId || o.assigned_rider_id === selectedRiderId;
        const rName = o.assigned_rider_id ? riderNames[o.assigned_rider_id] || `Rider ${o.assigned_rider_id.slice(0, 6)}` : "Unassigned";

        if (o.assigned_route?.polyline && o.assigned_route.polyline.length >= 2) {
          if (isHighlighted && selectedRiderId) {
            L.polyline(o.assigned_route.polyline, { color: "#ffffff", weight: 8, opacity: 0.85 }).addTo(group);
          }
          const poly = L.polyline(o.assigned_route.polyline, {
            color: rColor,
            weight: isHighlighted ? (selectedRiderId ? 5 : 4) : 2,
            opacity: isHighlighted ? (selectedRiderId ? 0.95 : 0.72) : 0.14,
            dashArray: o.late_alert ? "8 6" : undefined,
          }).bindPopup(
            `<b>${o.external_ref} (${o.assigned_route.label || "Fastest"})</b><br/>` +
              `<span style="color:${rColor};font-weight:700">● ${rName}</span><br/>` +
              `${o.assigned_route.distance_km} km • ~${o.assigned_route.eta_min} min<br/>` +
              `<i>${routeSourceLabel(o.assigned_route)}</i>`
          );
          if (onSelectOrder) poly.on("click", () => onSelectOrder(o));
          poly.addTo(group);
        }

        const pin = L.circleMarker([o.drop_lat, o.drop_lng], {
          radius: isHighlighted ? 6 : 4,
          color: o.late_alert ? "#dc2626" : "#ffffff",
          fillColor: rColor,
          fillOpacity: isHighlighted ? 0.92 : 0.25,
          weight: o.late_alert ? 3 : 2,
        }).bindPopup(
          `<b>${o.external_ref}</b><br/><span style="color:${rColor};font-weight:700">● ${rName}</span><br/>${o.status} • ETA ${o.eta_minutes}m`
        );
        if (onSelectOrder) pin.on("click", () => onSelectOrder(o));
        pin.addTo(group);
      }
    }
  }, [orders, focusOrder, customerRiderPin, routes, selectedRouteId, onSelectRoute, onSelectOrder, hotspots, incidents, showHotspots, riderIds, selectedRiderId, riderNames]);

  // Smoothly animated rider marker gliding (~900ms lerp between GPS updates)
  useEffect(() => {
    const group = riderLayerRef.current;
    if (!group) return;
    const seen = new Set<string>();
    const stableIds = riderIds && riderIds.length > 0 ? riderIds : riders.map((r) => r.rider_id).sort();

    for (const r of riders) {
      if (r.lat == null || r.lng == null) continue;
      seen.add(r.rider_id);
      const color = getRiderColor(r.rider_id, stableIds);
      const isHighlighted = !selectedRiderId || r.rider_id === selectedRiderId;
      const border = r.stale_gps_alert ? "#dc2626" : "#ffffff";
      const rName = riderNames[r.rider_id] || `Rider ${r.rider_id.slice(0, 6)}`;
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
        existing.setStyle({
          color: border,
          fillColor: color,
          fillOpacity: isHighlighted ? 0.96 : 0.25,
          weight: r.stale_gps_alert ? 3 : 2.5,
        });
      } else {
        const marker = L.circleMarker([r.lat, r.lng], {
          radius: 10,
          color: border,
          fillColor: color,
          fillOpacity: isHighlighted ? 0.96 : 0.25,
          weight: r.stale_gps_alert ? 3 : 2.5,
        }).bindPopup(
          `<b style="color:${color}">● ${rName}</b><br/>${r.status.toUpperCase()}${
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
  }, [riders, onSelectRider, riderIds, selectedRiderId, riderNames]);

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
