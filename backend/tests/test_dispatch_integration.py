import pytest
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_dispatch_ml_suggest_auto_assign_manual_and_logs(client, db_setup):
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])

    # Model metadata confirms locally-trained ML artifact is loaded
    info = await client.get("/api/v1/dispatch/model-info", headers=disp_h)
    assert info.status_code == 200
    assert info.json()["loaded"] is True
    assert info.json()["version"] == "hgb-dispatch-v3.0-1m"

    # Order 1: cold-chain + fragile (only rider1 qualifies)
    o1 = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "Cold Hub",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Hospital",
                "drop_lat": 12.9760,
                "drop_lng": 77.6010,
                "customer_contact": "+919000000010",
                "temp_control": True,
                "fragile": True,
                "urgency": "critical",
            },
        )
    ).json()

    # Order 2: exceeds everyone's weight capacity -> unassigned with explanation
    o2 = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer2"],
                "pickup_address": "Warehouse",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Factory",
                "drop_lat": 12.9900,
                "drop_lng": 77.6200,
                "customer_contact": "+919000000011",
                "weight_kg": 500.0,
            },
        )
    ).json()

    # Order 3: manually allotted
    o3 = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "Bakery",
                "pickup_lat": 12.9720,
                "pickup_lng": 77.5950,
                "drop_address": "Office",
                "drop_lat": 12.9790,
                "drop_lng": 77.6020,
                "customer_contact": "+919000000012",
            },
        )
    ).json()

    # Manual allotment logs mode="manual"
    man = await client.post(
        f"/api/v1/orders/{o3['id']}/assign",
        headers=disp_h,
        json={"rider_id": db_setup["rider2_id"], "reason": "Preferred local rider"},
    )
    assert man.status_code == 200

    # AI suggest returns score + rejected riders ("why not others?")
    sugg = await client.post("/api/v1/dispatch/suggest", headers=disp_h, json={"order_ids": [o1["id"], o2["id"]], "traffic_factor": 1.2})
    assert sugg.status_code == 200
    sdata = sugg.json()
    assert sdata["ml_loaded"] is True
    smap = {s["order_id"]: s for s in sdata["suggestions"]}
    assert o1["id"] in smap
    assert smap[o1["id"]]["rider_id"] == db_setup["rider1_id"]
    assert smap[o1["id"]]["predicted_score"] > 0
    assert len(smap[o1["id"]]["rejected_riders"]) >= 1
    assert any(u["order_id"] == o2["id"] for u in sdata["unassigned"])

    # AI auto-assign automatically allots o1 and logs both assigned & unassigned decisions
    auto = await client.post("/api/v1/dispatch/auto-assign", headers=disp_h, json={"order_ids": [o1["id"], o2["id"]]})
    assert auto.status_code == 200
    adata = auto.json()
    assert adata["mode"] == "ai_auto"
    assert adata["solver_used"] is not None
    assert adata["matrix_source"] is not None
    if sdata.get("ortools_available"):
        assert adata["solver_used"] == "ortools-pdptw-cost-v2"
    assert adata["assigned_count"] == 1
    assert adata["assigned"][0]["order_id"] == o1["id"]

    # Unified dispatch decision log records manual + ai_auto + ai_unassigned
    logs = (await client.get("/api/v1/dispatch/logs", headers=disp_h)).json()
    modes = {l["mode"] for l in logs}
    assert {"manual", "ai_auto", "ai_unassigned"}.issubset(modes)
    ai_entry = next(l for l in logs if l["mode"] == "ai_auto")
    un_entry = next(l for l in logs if l["mode"] == "ai_unassigned")
    assert ai_entry["model_version"] == "hgb-dispatch-v3.0-1m"
    assert ai_entry["predicted_score"] is not None
    assert ai_entry["feature_snapshot"] is not None
    assert ai_entry["cost_breakdown"] is not None
    assert ai_entry["chosen_vehicle_type"] is not None
    assert ai_entry["solver_used"] is not None
    assert un_entry["solver_used"] is not None

    # Deliver o1 and verify append-only assignment_outcomes row is created automatically
    r1_h = await login_as(client, db_setup["emails"]["rider1"], device_uid="r1-out")
    for st in ("ACCEPTED", "ARRIVED_PICKUP", "PICKED_UP", "IN_TRANSIT", "ARRIVED_DROP"):
        assert (await client.post(f"/api/v1/orders/{o1['id']}/status", headers=r1_h, json={"to_status": st})).status_code == 200
    assert (
        await client.post(
            f"/api/v1/orders/{o1['id']}/status",
            headers=r1_h,
            json={"to_status": "DELIVERED", "otp": o1["delivery_otp"]},
        )
    ).status_code == 200
    outcomes = (await client.get("/api/v1/dispatch/outcomes", headers=disp_h)).json()
    assert any(oc["order_id"] == o1["id"] and oc["final_status"] == "DELIVERED" for oc in outcomes)
