"""Idempotent seed script: 1 org, all 6 roles, 10 riders, vehicles, 30 orders, initial GPS & audit logs."""
import asyncio
import os
import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db import AsyncSessionLocal, init_db
from app.models import AuditLog, LocationPing, Order, Organisation, Rider, Role, StatusEvent, User, UserRole, Vehicle
from app.rbac import ROLES
from app.security import encrypt_pii, hash_password

DEMO_PASSWORD = os.getenv("SEED_DEMO_PASSWORD", "")
if not DEMO_PASSWORD:
    raise RuntimeError("Set SEED_DEMO_PASSWORD before running scripts/seed.py (never seed default passwords in prod).")
BASE_LAT = 12.9716
BASE_LNG = 77.5946


async def _ensure_role(db, org_id: str, name: str) -> Role:
    res = await db.execute(select(Role).where(Role.org_id == org_id, Role.name == name))
    role = res.scalar_one_or_none()
    if not role:
        role = Role(org_id=org_id, name=name)
        db.add(role)
        await db.flush()
    return role


async def _ensure_user(db, org_id: str, email: str, full_name: str, phone: str, role_obj: Role) -> User:
    res = await db.execute(select(User).where(User.email == email))
    user = res.scalar_one_or_none()
    if not user:
        user = User(
            org_id=org_id,
            email=email,
            full_name=full_name,
            phone_enc=encrypt_pii(phone),
            password_hash=hash_password(DEMO_PASSWORD),
            is_active=True,
            mfa_enabled=(role_obj.name in ("super_admin", "admin")),
        )
        db.add(user)
        await db.flush()
        db.add(UserRole(org_id=org_id, user_id=user.id, role_id=role_obj.id))
    return user


async def seed() -> None:
    await init_db()
    rng = random.Random(42)
    now = datetime.now(timezone.utc)

    async with AsyncSessionLocal() as db:
        org_res = await db.execute(select(Organisation).where(Organisation.slug == "metro-express"))
        org = org_res.scalar_one_or_none()
        if not org:
            org = Organisation(
                name="Metro Express Delivery",
                slug="metro-express",
                auto_assign_enabled=False,
                location_retention_days=30,
            )
            db.add(org)
            await db.flush()

        role_map = {}
        for rname in ROLES:
            role_map[rname] = await _ensure_role(db, org.id, rname)

        super_admin = await _ensure_user(db, org.id, "superadmin@dispatchlive.local", "Aarav Mehta", "+919000000001", role_map["super_admin"])
        await _ensure_user(db, org.id, "admin@dispatchlive.local", "Priya Sharma", "+919000000002", role_map["admin"])
        dispatcher = await _ensure_user(db, org.id, "dispatcher@dispatchlive.local", "Rohan Verma", "+919000000003", role_map["dispatcher"])
        await _ensure_user(db, org.id, "auditor@dispatchlive.local", "Neha Iyer", "+919000000004", role_map["auditor"])

        customers = []
        for i in range(1, 6):
            c = await _ensure_user(
                db,
                org.id,
                f"customer{i}@dispatchlive.local",
                f"Customer {i}",
                f"+91988800000{i}",
                role_map["customer"],
            )
            customers.append(c)

        riders: list[Rider] = []
        for i in range(1, 11):
            ru = await _ensure_user(
                db,
                org.id,
                f"rider{i}@dispatchlive.local",
                f"Rider {i}",
                f"+9197770000{i:02d}",
                role_map["rider"],
            )
            r_res = await db.execute(select(Rider).where(Rider.user_id == ru.id))
            rider = r_res.scalar_one_or_none()
            if not rider:
                vtype = "refrigerated_van" if i <= 2 else ("tempo" if i == 3 else ("tata_ace" if i == 4 else ("ev_scooter" if i <= 8 else "motorbike")))
                cap_kg = 180.0 if vtype == "refrigerated_van" else (450.0 if vtype == "tempo" else (750.0 if vtype == "tata_ace" else 35.0))
                cap_vol = 3.0 if vtype in ("refrigerated_van", "tempo", "tata_ace") else 0.4
                vehicle = Vehicle(
                    org_id=org.id,
                    plate_number=f"KA-01-DL-{1000 + i}",
                    vehicle_type=vtype,
                    capacity_kg=cap_kg,
                    capacity_vol=cap_vol,
                    cold_chain=(i <= 2),
                )
                db.add(vehicle)
                await db.flush()
                lat = BASE_LAT + rng.uniform(-0.04, 0.04)
                lng = BASE_LNG + rng.uniform(-0.04, 0.04)
                rider = Rider(
                    org_id=org.id,
                    user_id=ru.id,
                    vehicle_id=vehicle.id,
                    on_shift=(i <= 8),
                    status="available" if i <= 8 else "offline",
                    trust_score=round(rng.uniform(0.68, 0.98), 2),
                    cod_cap=15000.0 if i <= 5 else 8000.0,
                    current_cod=round(rng.uniform(0, 1500), 2),
                    shift_hours_limit=8.0,
                    last_lat=lat,
                    last_lng=lng,
                    last_ping_at=now - timedelta(seconds=rng.randint(5, 90)),
                )
                db.add(rider)
                await db.flush()
                db.add(
                    LocationPing(
                        org_id=org.id,
                        rider_id=rider.id,
                        seq=1,
                        lat=lat,
                        lng=lng,
                        speed_mps=rng.uniform(0, 8),
                        battery_pct=rng.uniform(45, 98),
                        recorded_at=rider.last_ping_at,
                    )
                )
            riders.append(rider)

        existing_orders = (await db.execute(select(Order).where(Order.org_id == org.id))).scalars().all()
        if len(existing_orders) < 30:
            otp_hash = hash_password("123456")
            statuses = ["CREATED", "ASSIGNED", "ACCEPTED", "IN_TRANSIT", "ARRIVED_DROP", "DELIVERED", "FAILED"]
            urgencies = ["normal", "normal", "high", "urgent", "critical"]
            for idx in range(len(existing_orders) + 1, 31):
                st = statuses[idx % len(statuses)]
                assigned = riders[idx % 8].id if st != "CREATED" else None
                cust = customers[idx % len(customers)]
                o = Order(
                    org_id=org.id,
                    external_ref=f"ORD-SEED-{idx:03d}",
                    customer_id=cust.id,
                    assigned_rider_id=assigned,
                    status=st,
                    pickup_address_enc=encrypt_pii(f"{idx} MG Road Hub, Bengaluru") or "",
                    pickup_lat=BASE_LAT + rng.uniform(-0.03, 0.03),
                    pickup_lng=BASE_LNG + rng.uniform(-0.03, 0.03),
                    drop_address_enc=encrypt_pii(f"{idx * 3} Indiranagar Sector {idx % 9 + 1}, Bengaluru") or "",
                    drop_lat=BASE_LAT + rng.uniform(-0.05, 0.05),
                    drop_lng=BASE_LNG + rng.uniform(-0.05, 0.05),
                    customer_contact_enc=encrypt_pii(f"+91990000{idx:04d}") or "",
                    weight_kg=round(rng.uniform(0.5, 18.0), 1),
                    volume_m3=round(rng.uniform(0.01, 0.25), 3),
                    fragile=(idx % 5 == 0),
                    temp_control=(idx % 6 == 0),
                    is_bulky=(idx % 7 == 0),
                    narrow_lane=(idx % 4 == 0 and idx % 7 != 0),
                    urgency=urgencies[idx % len(urgencies)],
                    cod_amount=float(rng.choice([0, 0, 250, 499, 1200, 2400])),
                    cod_collected=(st == "DELIVERED"),
                    otp_hash=otp_hash,
                    failure_reason="Customer unavailable" if st == "FAILED" else None,
                    sla_due_at=now + timedelta(minutes=rng.randint(-15, 90)),
                )
                db.add(o)
                await db.flush()
                db.add(
                    StatusEvent(
                        org_id=org.id,
                        order_id=o.id,
                        from_status=None,
                        to_status=st,
                        actor_id=dispatcher.id,
                    )
                )

        db.add(
            AuditLog(
                org_id=org.id,
                actor_id=super_admin.id,
                actor_role="super_admin",
                action="system.seed",
                resource_type="organisation",
                resource_id=org.id,
                after_state={"riders": 10, "orders": 30},
            )
        )
        await db.commit()
        print("Seeded DispatchLive: 1 org, 6 roles, 10 riders, 10 vehicles, 30 orders.")


if __name__ == "__main__":
    asyncio.run(seed())
