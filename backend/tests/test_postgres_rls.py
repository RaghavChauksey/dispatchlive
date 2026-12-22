"""PostgreSQL Row-Level Security (RLS) verification tests.

Runs in GitHub Actions against a real PostGIS service container using a
non-superuser, non-table-owner role (`app_user`) so RLS cannot be bypassed.
Skipped automatically when running locally on SQLite.
"""
import os
import uuid
from datetime import datetime, timezone

import pytest

APP_DB_URL = os.getenv("APP_DB_URL")
ADMIN_DB_URL = os.getenv("ADMIN_DB_URL")

pytestmark = pytest.mark.skipif(
    not (APP_DB_URL and ADMIN_DB_URL),
    reason="Requires live PostgreSQL via APP_DB_URL and ADMIN_DB_URL (runs in GitHub Actions)",
)


def test_postgres_rls_isolates_tenants_and_denies_unset_org():
    import psycopg2

    org_a = str(uuid.uuid4())
    org_b = str(uuid.uuid4())
    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())
    order_a = str(uuid.uuid4())
    order_b = str(uuid.uuid4())
    now = datetime.now(timezone.utc)

    # Seed two orgs as table owner
    with psycopg2.connect(ADMIN_DB_URL) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO organisations (id, name, slug, auto_assign_enabled, dispatch_mode, location_retention_days, created_at) VALUES (%s, %s, %s, false, 'ai_suggest', 30, %s)", (org_a, "RLS Org A", f"rls-a-{org_a[:6]}", now))
        cur.execute("INSERT INTO organisations (id, name, slug, auto_assign_enabled, dispatch_mode, location_retention_days, created_at) VALUES (%s, %s, %s, false, 'ai_suggest', 30, %s)", (org_b, "RLS Org B", f"rls-b-{org_b[:6]}", now))
        cur.execute("INSERT INTO users (id, org_id, email, full_name, password_hash, is_active, mfa_enabled, token_version, created_at) VALUES (%s, %s, %s, 'A User', 'h', true, false, 1, %s)", (user_a, org_a, f"a-{user_a[:6]}@t.local", now))
        cur.execute("INSERT INTO users (id, org_id, email, full_name, password_hash, is_active, mfa_enabled, token_version, created_at) VALUES (%s, %s, %s, 'B User', 'h', true, false, 1, %s)", (user_b, org_b, f"b-{user_b[:6]}@t.local", now))
        cur.execute(
            "INSERT INTO orders (id, org_id, external_ref, customer_id, status, pickup_address_enc, pickup_lat, pickup_lng, drop_address_enc, drop_lat, drop_lng, customer_contact_enc, weight_kg, volume_m3, fragile, temp_control, urgency, cod_amount, cod_collected, anomaly_flag, created_at, updated_at) VALUES (%s,%s,'OA',%s,'CREATED','p',12.9,77.5,'d',12.95,77.55,'c',1,0.1,false,false,'normal',0,false,false,%s,%s)",
            (order_a, org_a, user_a, now, now),
        )
        cur.execute(
            "INSERT INTO orders (id, org_id, external_ref, customer_id, status, pickup_address_enc, pickup_lat, pickup_lng, drop_address_enc, drop_lat, drop_lng, customer_contact_enc, weight_kg, volume_m3, fragile, temp_control, urgency, cod_amount, cod_collected, anomaly_flag, created_at, updated_at) VALUES (%s,%s,'OB',%s,'CREATED','p',12.9,77.5,'d',12.95,77.55,'c',1,0.1,false,false,'normal',0,false,false,%s,%s)",
            (order_b, org_b, user_b, now, now),
        )
        conn.commit()

    # Query as non-superuser, non-owner app_user
    with psycopg2.connect(APP_DB_URL) as conn, conn.cursor() as cur:
        # 1. No org set -> must return ZERO rows
        cur.execute("SELECT id FROM orders WHERE id IN (%s, %s)", (order_a, order_b))
        assert cur.fetchall() == [], "Query without app.current_org_id must return zero rows!"

        # 2. Org A set -> sees ONLY Org A's order, NEVER Org B's
        cur.execute("SELECT set_config('app.current_org_id', %s, true)", (org_a,))
        cur.execute("SELECT id FROM orders WHERE id IN (%s, %s)", (order_a, order_b))
        rows = [r[0] for r in cur.fetchall()]
        assert rows == [order_a], f"Expected only Org A order, got {rows}"

        # 3. Org B set -> sees ONLY Org B's order
        cur.execute("SELECT set_config('app.current_org_id', %s, true)", (org_b,))
        cur.execute("SELECT id FROM orders WHERE id IN (%s, %s)", (order_a, order_b))
        rows = [r[0] for r in cur.fetchall()]
        assert rows == [order_b], f"Expected only Org B order, got {rows}"
