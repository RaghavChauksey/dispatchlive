"""WebSocket hub with per-role, org, ownership authorization & optional Redis pub/sub fan-out."""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger("dispatchlive.ws")

WS_PUBSUB_CHANNEL = "dispatchlive:ws:broadcast"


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
        self._instance_id = str(uuid.uuid4())
        self._sub_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

    async def register(self, client: WSClient) -> None:
        await client.websocket.accept()
        self._clients.append(client)

    def unregister(self, client: WSClient) -> None:
        if client in self._clients:
            self._clients.remove(client)

    @property
    def connection_count(self) -> int:
        return len(self._clients)

    async def _publish_redis(self, envelope: dict[str, Any]) -> None:
        from app.services.redis_store import location_cache

        r = location_cache._redis
        if r is None:
            return
        try:
            msg = json.dumps({**envelope, "origin": self._instance_id}, default=str)
            await r.publish(WS_PUBSUB_CHANNEL, msg)
        except Exception:
            pass

    async def _handle_remote_message(self, raw_data: str) -> None:
        try:
            env = json.loads(raw_data)
        except Exception:
            return
        if env.get("origin") == self._instance_id:
            return
        kind = env.get("kind")
        if kind == "location":
            await self._deliver_location_local(env["org_id"], env["rider_id"], env["payload"])
        elif kind == "order_event":
            await self._deliver_order_event_local(
                env["org_id"], env["order_id"], env.get("rider_id"), env["customer_id"], env["event"]
            )
        elif kind == "admin_alert":
            await self._deliver_admin_alert_local(env["org_id"], env["event"])

    async def start_redis_subscriber(self) -> None:
        from app.services.redis_store import location_cache

        r = location_cache._redis
        if r is None or self._sub_task is not None:
            return
        self._stop_event.clear()

        async def _run() -> None:
            pubsub = r.pubsub()
            try:
                await pubsub.subscribe(WS_PUBSUB_CHANNEL)
                while not self._stop_event.is_set():
                    msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                    if msg and msg.get("data"):
                        await self._handle_remote_message(str(msg["data"]))
                    await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.warning("Redis WS subscriber stopped: %s", exc)
            finally:
                try:
                    await pubsub.unsubscribe(WS_PUBSUB_CHANNEL)
                    await pubsub.close()
                except Exception:
                    pass

        self._sub_task = asyncio.create_task(_run())

    async def stop_redis_subscriber(self) -> None:
        self._stop_event.set()
        if self._sub_task is not None:
            self._sub_task.cancel()
            try:
                await self._sub_task
            except (asyncio.CancelledError, Exception):
                pass
            self._sub_task = None

    async def _deliver_location_local(self, org_id: str, rider_id: str, payload: dict[str, Any]) -> None:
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

    async def broadcast_location(self, org_id: str, rider_id: str, payload: dict[str, Any]) -> None:
        await self._deliver_location_local(org_id, rider_id, payload)
        await self._publish_redis({"kind": "location", "org_id": org_id, "rider_id": rider_id, "payload": payload})

    async def _deliver_order_event_local(
        self, org_id: str, order_id: str, rider_id: str | None, customer_id: str, event: dict[str, Any]
    ) -> None:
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

    async def broadcast_order_event(
        self, org_id: str, order_id: str, rider_id: str | None, customer_id: str, event: dict[str, Any]
    ) -> None:
        await self._deliver_order_event_local(org_id, order_id, rider_id, customer_id, event)
        await self._publish_redis(
            {
                "kind": "order_event",
                "org_id": org_id,
                "order_id": order_id,
                "rider_id": rider_id,
                "customer_id": customer_id,
                "event": event,
            }
        )

    async def _deliver_admin_alert_local(self, org_id: str, event: dict[str, Any]) -> None:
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

    async def broadcast_to_org_admins(self, org_id: str, event: dict[str, Any]) -> None:
        await self._deliver_admin_alert_local(org_id, event)
        await self._publish_redis({"kind": "admin_alert", "org_id": org_id, "event": event})


ws_hub = ConnectionHub()
