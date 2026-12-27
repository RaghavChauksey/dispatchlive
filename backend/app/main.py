import json
import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select, text

from app.auth import decode_token, get_user_roles
from app.config import get_settings
from app.db import AsyncSessionLocal, get_db, init_db
from app.models import Order, Rider, User
from app.routers import audit, auth, dispatch, locations, notifications, orders, orgs, privacy, reports, routing
from app.security import rate_limiter
from app.services.auto_dispatch import start_auto_dispatch_loop, stop_auto_dispatch_loop
from app.services.redis_store import location_cache
from app.state_machine import ACTIVE_TRACKING_STATUSES
from app.ws import WSClient, ws_hub

settings = get_settings()

logging.basicConfig(level=logging.INFO, format="%(message)s")
# Prevent httpx/httpcore INFO logs from printing full URLs (which include ?key=...)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("dispatchlive")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.validate_production_secrets()
    await init_db()
    await location_cache.connect()
    await ws_hub.start_redis_subscriber()
    start_auto_dispatch_loop()
    try:
        yield
    finally:
        await stop_auto_dispatch_loop()
        await ws_hub.stop_redis_subscriber()


app = FastAPI(
    title="DispatchLive API",
    version="1.0.0",
    description="Multi-user, multi-tenant live delivery dispatch platform API.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(:\d+)?" if settings.app_env != "prod" else None,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-Device-ID"],
)


@app.middleware("http")
async def security_and_logging_middleware(request: Request, call_next):
    req_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    client_ip = request.client.host if request.client else "unknown"
    start = time.monotonic()

    if settings.app_env != "test" and not request.url.path.startswith(("/healthz", "/readyz")):
        if not await rate_limiter.allow_async(f"{client_ip}:{request.url.path}", settings.rate_limit_per_minute):
            return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded"})

    response = await call_next(request)
    duration_ms = round((time.monotonic() - start) * 1000, 2)

    response.headers["X-Request-ID"] = req_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"

    logger.info(
        json.dumps(
            {
                "request_id": req_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
                "ip": client_ip,
            }
        )
    )
    return response


@app.get("/healthz", tags=["health"])
async def healthz():
    return {"status": "ok", "service": "dispatchlive-api"}


@app.get("/readyz", tags=["health"])
async def readyz():
    db_ok = False
    async with AsyncSessionLocal() as session:
        try:
            await session.execute(text("SELECT 1"))
            db_ok = True
        except Exception:
            db_ok = False
    redis_ok = await location_cache.ping()
    status_code = 200 if (db_ok and redis_ok) else 503
    return JSONResponse(
        status_code=status_code,
        content={"status": "ready" if status_code == 200 else "degraded", "db": db_ok, "redis": redis_ok, "ws_connections": ws_hub.connection_count},
    )


@app.websocket("/ws/live")
async def websocket_live(websocket: WebSocket, token: str = Query(...)):
    try:
        payload = decode_token(token)
        if payload.get("token_use") != "access":
            await websocket.close(code=4401)
            return
        user_id = payload.get("sub")
        async with AsyncSessionLocal() as db:
            u = (await db.execute(select(User).where(User.id == user_id, User.is_active == True))).scalar_one_or_none()  # noqa: E712
            if not u or int(payload.get("tv", 0)) != u.token_version:
                await websocket.close(code=4401)
                return
            roles = await get_user_roles(db, u.id)
            role = roles[0] if roles else "customer"
            rider_id = None
            active_riders_for_customer: set[str] = set()
            if role == "rider":
                r = (await db.execute(select(Rider).where(Rider.user_id == u.id))).scalar_one_or_none()
                rider_id = r.id if r else None
            elif role == "customer":
                ords = (
                    await db.execute(
                        select(Order).where(Order.customer_id == u.id, Order.status.in_(ACTIVE_TRACKING_STATUSES))
                    )
                ).scalars().all()
                active_riders_for_customer = {o.assigned_rider_id for o in ords if o.assigned_rider_id}
    except Exception:
        await websocket.close(code=4401)
        return

    client = WSClient(
        websocket=websocket,
        user_id=u.id,
        org_id=u.org_id,
        role=role,
        rider_id=rider_id,
        active_rider_ids_for_customer=active_riders_for_customer,
    )
    await ws_hub.register(client)
    try:
        await websocket.send_json({"type": "connected", "role": role, "org_id": u.org_id})
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        ws_hub.unregister(client)
    except Exception:
        ws_hub.unregister(client)


app.include_router(auth.router)
app.include_router(orgs.router)
app.include_router(orders.router)
app.include_router(locations.router)
app.include_router(dispatch.router)
app.include_router(audit.router)
app.include_router(reports.router)
app.include_router(privacy.router)
app.include_router(notifications.router)
app.include_router(routing.router)
