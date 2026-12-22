import csv
import io
from collections import Counter, defaultdict

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user
from app.db import get_db
from app.geo import haversine_meters
from app.models import CodLedger, Order, Rider, User
from app.rbac import require_permission

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


async def _build_summary(db: AsyncSession, user: AuthUser) -> dict:
    ord_stmt = select(Order)
    r_stmt = select(Rider)
    cod_stmt = select(CodLedger)
    if user.role != "super_admin":
        ord_stmt = ord_stmt.where(Order.org_id == user.org_id)
        r_stmt = r_stmt.where(Rider.org_id == user.org_id)
        cod_stmt = cod_stmt.where(CodLedger.org_id == user.org_id)

    orders = list((await db.execute(ord_stmt)).scalars().all())
    riders = {r.id: r for r in (await db.execute(r_stmt)).scalars().all()}
    cod_entries = list((await db.execute(cod_stmt)).scalars().all())

    delivered_by_rider: dict[str, int] = defaultdict(int)
    dist_by_rider: dict[str, float] = defaultdict(float)
    failed_reasons: Counter[str] = Counter()
    delivered_count = 0
    on_time_count = 0
    total_distance_km = 0.0
    total_cod_expected = 0.0
    total_cod_collected = 0.0

    for o in orders:
        dist_km = haversine_meters(o.pickup_lat, o.pickup_lng, o.drop_lat, o.drop_lng) / 1000.0
        if o.status == "DELIVERED":
            delivered_count += 1
            total_distance_km += dist_km
            if o.assigned_rider_id:
                delivered_by_rider[o.assigned_rider_id] += 1
                dist_by_rider[o.assigned_rider_id] += dist_km
            if o.sla_due_at is None or o.updated_at <= o.sla_due_at:
                on_time_count += 1
        elif o.status == "FAILED":
            failed_reasons[o.failure_reason or "Unspecified"] += 1
        if o.cod_amount > 0:
            total_cod_expected += o.cod_amount
            if o.cod_collected:
                total_cod_collected += o.cod_amount

    rider_rows = []
    for rid, r in riders.items():
        u = (await db.execute(select(User).where(User.id == r.user_id))).scalar_one_or_none()
        d_km = round(dist_by_rider.get(rid, 0.0), 2)
        rider_rows.append(
            {
                "rider_id": rid,
                "rider_name": u.full_name if u else rid,
                "deliveries": delivered_by_rider.get(rid, 0),
                "distance_km": d_km,
                "estimated_cost_usd": round(d_km * 0.45 + delivered_by_rider.get(rid, 0) * 1.2, 2),
                "current_cod": round(r.current_cod, 2),
            }
        )

    on_time_pct = round((on_time_count / delivered_count) * 100.0, 1) if delivered_count else 0.0
    return {
        "total_orders": len(orders),
        "delivered_orders": delivered_count,
        "failed_orders": sum(failed_reasons.values()),
        "on_time_pct": on_time_pct,
        "total_distance_km": round(total_distance_km, 2),
        "estimated_total_cost_usd": round(sum(r["estimated_cost_usd"] for r in rider_rows), 2),
        "failed_reasons": dict(failed_reasons),
        "cod_reconciliation": {
            "expected": round(total_cod_expected, 2),
            "collected": round(total_cod_collected, 2),
            "ledger_entries": len(cod_entries),
            "pending": round(max(0.0, total_cod_expected - total_cod_collected), 2),
        },
        "deliveries_per_rider": rider_rows,
    }


@router.get("/summary")
async def reports_summary(user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_permission(user.role, "reports:read")
    return await _build_summary(db, user)


@router.get("/export.csv")
async def export_reports_csv(user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_permission(user.role, "reports:export")
    summary = await _build_summary(db, user)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["rider_id", "rider_name", "deliveries", "distance_km", "estimated_cost_usd", "current_cod"])
    for row in summary["deliveries_per_rider"]:
        writer.writerow(
            [row["rider_id"], row["rider_name"], row["deliveries"], row["distance_km"], row["estimated_cost_usd"], row["current_cod"]]
        )
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="dispatchlive-report.csv"'},
    )
