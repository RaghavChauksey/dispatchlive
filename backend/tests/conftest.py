import os
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./test_dispatchlive.db"
os.environ["REDIS_ENABLED"] = "false"

from app.config import get_settings

get_settings.cache_clear()

from app.db import AsyncSessionLocal, engine, init_db
from app.main import app
from app.models import Base, Organisation, Rider, Role, User, UserRole, Vehicle
from app.rbac import ROLES
from app.security import encrypt_pii, hash_password
from app.services.redis_store import location_cache

PASSWORD = "TestPassword@123!"


@pytest_asyncio.fixture(scope="function")
async def db_setup():
    location_cache.reset_memory()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await init_db()

    async with AsyncSessionLocal() as db:
        org_a = Organisation(name="Org Alpha", slug="org-alpha")
        org_b = Organisation(name="Org Beta", slug="org-beta")
        db.add_all([org_a, org_b])
        await db.flush()

        roles_a = {}
        roles_b = {}
        for rname in ROLES:
            ra = Role(org_id=org_a.id, name=rname)
            rb = Role(org_id=org_b.id, name=rname)
            db.add_all([ra, rb])
            roles_a[rname] = ra
            roles_b[rname] = rb
        await db.flush()

        pw = hash_password(PASSWORD)

        async def mk_user(org_id, email, name, role_obj):
            u = User(org_id=org_id, email=email, full_name=name, phone_enc=encrypt_pii("+919999999999"), password_hash=pw)
            db.add(u)
            await db.flush()
            db.add(UserRole(org_id=org_id, user_id=u.id, role_id=role_obj.id))
            return u

        users = {
            "super_admin": await mk_user(org_a.id, "sa@alpha.test", "Super Admin", roles_a["super_admin"]),
            "admin": await mk_user(org_a.id, "admin@alpha.test", "Admin A", roles_a["admin"]),
            "dispatcher": await mk_user(org_a.id, "disp@alpha.test", "Dispatcher A", roles_a["dispatcher"]),
            "auditor": await mk_user(org_a.id, "auditor@alpha.test", "Auditor A", roles_a["auditor"]),
            "rider1": await mk_user(org_a.id, "r1@alpha.test", "Rider One", roles_a["rider"]),
            "rider2": await mk_user(org_a.id, "r2@alpha.test", "Rider Two", roles_a["rider"]),
            "customer1": await mk_user(org_a.id, "c1@alpha.test", "Customer One", roles_a["customer"]),
            "customer2": await mk_user(org_a.id, "c2@alpha.test", "Customer Two", roles_a["customer"]),
            "admin_b": await mk_user(org_b.id, "admin@beta.test", "Admin B", roles_b["admin"]),
        }

        v1 = Vehicle(org_id=org_a.id, plate_number="KA-01-A", vehicle_type="refrigerated_van", capacity_kg=100, capacity_vol=2.0, cold_chain=True)
        v2 = Vehicle(org_id=org_a.id, plate_number="KA-01-B", vehicle_type="bike", capacity_kg=20, capacity_vol=0.2, cold_chain=False)
        db.add_all([v1, v2])
        await db.flush()

        r1 = Rider(org_id=org_a.id, user_id=users["rider1"].id, vehicle_id=v1.id, on_shift=True, status="available", trust_score=0.95, cod_cap=5000, last_lat=12.9716, last_lng=77.5946)
        r2 = Rider(org_id=org_a.id, user_id=users["rider2"].id, vehicle_id=v2.id, on_shift=True, status="available", trust_score=0.60, cod_cap=500, last_lat=12.9800, last_lng=77.6000)
        db.add_all([r1, r2])
        await db.commit()

        return {
            "org_a": org_a.id,
            "org_b": org_b.id,
            "users": {k: v.id for k, v in users.items()},
            "emails": {k: v.email for k, v in users.items()},
            "rider1_id": r1.id,
            "rider2_id": r2.id,
        }


@pytest_asyncio.fixture
async def client(db_setup):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def login_as(client: AsyncClient, email: str, device_uid: str | None = None) -> dict[str, str]:
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD, "device_uid": device_uid})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}
