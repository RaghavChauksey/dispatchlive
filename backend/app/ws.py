"""WebSocket hub with per-role, org, and ownership authorization."""
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket


@dataclass
class WSClient:
    websocket: WebSocket
    user_id: str
    org_id: str
    role: str
    rider_id: str | None = None
    allowed_order_ids: set[str] = field(default_factory=set)
    active_rider_ids_for_customer: set[str] = field(default_factory=set)


class ConnectionHub:
    def __init__(self) -> None:
        self._clients: list[WSClient] = []

    async def register(self, client: WSClient) -> None:
        await client.websocket.accept()
        self._clients.append(client)

    def unregister(self, client: WSClient) -> None:
        if client in self._clients:
            self._clients.remove(client)

    @property
    def connection_count(self) -> int:
        return len(self._clients)

    async def broadcast_location(self, org_id: str, rider_id: str, payload: dict[str, Any]) -> None:
        dead: list[WSClient] = []
        message = {"type": "location_update", "data": payload}
        for c in list(self._clients):
            # Strict tenant + role + ownership enforcement
            authorized = False
            if c.role == "super_admin":
                authorized = True
            elif c.org_id == org_id:
                if c.role in ("admin", "dispatcher"):
                    authorized = True
                elif c.role == "rider" and c.rider_id == rider_id:
                    authorized = True
                elif c.role == "customer" and rider_id in c.active_rider_ids_for_customer:
                    authorized = True
            if not authorized:
                continue
            try:
                await c.websocket.send_json(message)
            except Exception:
                dead.append(c)
        for d in dead:
            self.unregister(d)

    async def broadcast_order_event(self, org_id: str, order_id: str, rider_id: str | None, customer_id: str, event: dict[str, Any]) -> None:
        dead: list[WSClient] = []
        message = {"type": "order_event", "data": event}
        status = event.get("status")
        for c in list(self._clients):
            # Customer stops receiving rider location after terminal status
            if c.role == "customer" and c.user_id == customer_id and rider_id:
                if status in ("ACCEPTED", "ARRIVED_PICKUP", "PICKED_UP", "IN_TRANSIT", "ARRIVED_DROP"):
                    c.active_rider_ids_for_customer.add(rider_id)
                elif status in ("DELIVERED", "FAILED", "CANCELLED"):
                    c.active_rider_ids_for_customer.discard(rider_id)

            authorized = False
            if c.role == "super_admin":
                authorized = True
            elif c.org_id == org_id:
                if c.role in ("admin", "dispatcher", "auditor"):
                    authorized = True
                elif c.role == "rider" and rider_id and c.rider_id == rider_id:
                    authorized = True
                elif c.role == "customer" and c.user_id == customer_id:
                    authorized = True
            if not authorized:
                continue
            try:
                await c.websocket.send_json(message)
            except Exception:
                dead.append(c)
        for d in dead:
            self.unregister(d)

    async def broadcast_to_org_admins(self, org_id: str, event: dict[str, Any]) -> None:
        dead: list[WSClient] = []
        message = {"type": "dispatch_alert", "data": event}
        for c in list(self._clients):
            authorized = (c.role == "super_admin") or (c.org_id == org_id and c.role in ("admin", "dispatcher", "auditor"))
            if not authorized:
                continue
            try:
                await c.websocket.send_json(message)
            except Exception:
                dead.append(c)
        for d in dead:
            self.unregister(d)


ws_hub = ConnectionHub()
