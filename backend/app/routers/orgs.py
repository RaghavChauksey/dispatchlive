from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user, get_user_roles
from app.db import get_db
from app.models import CodDeposit, CodLedger, Organisation, Rider, RiderApplication, Role, User, UserRole, Vehicle
from app.rbac import ROLES, assert_same_org, require_permission
from app.schemas import CodDepositRequest, OrgCreate, OrgSettingsUpdate, RiderApplicationCreate, RiderEnrollUserRequest, RiderShiftRequest, RoleChangeRequest, UserCreate, VehicleCreate
from app.security import encrypt_pii, hash_password, mask_phone, decrypt_pii
from app.services.audit import write_audit_log
from app.services.auto_dispatch import set_org_auto_paused

router = APIRouter(prefix="/api/v1", tags=["orgs-admin"])


@router.get("/orgs")
async def list_orgs(user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_permission(user.role, "orgs:manage")
    res = await db.execute(select(Organisation))
    return [
        {
            "id": o.id,
            "name": o.name,
            "slug": o.slug,
            "auto_assign_enabled": o.auto_assign_enabled,
            "location_retention_days": o.location_retention_days,
        }
        for o in res.scalars().all()
    ]


@router.post("/orgs", status_code=201)
async def create_org(
    payload: OrgCreate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "orgs:manage")
    org = Organisation(
        name=payload.name,
        slug=payload.slug,
        auto_assign_enabled=payload.auto_assign_enabled,
        location_retention_days=payload.location_retention_days,
    )
    db.add(org)
    await db.flush()
    for role_name in ROLES:
        db.add(Role(org_id=org.id, name=role_name))
    await write_audit_log(
        db,
        org_id=org.id,
        actor_id=user.id,
        actor_role=user.role,
        action="org.create",
        resource_type="organisation",
        resource_id=org.id,
        after_state={"name": org.name, "slug": org.slug},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"id": org.id, "name": org.name, "slug": org.slug}


@router.patch("/orgs/settings")
async def update_org_settings(
    payload: OrgSettingsUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "orgs:settings")
    res = await db.execute(select(Organisation).where(Organisation.id == user.org_id))
    org = res.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organisation not found")
    before = {
        "auto_assign_enabled": org.auto_assign_enabled,
        "dispatch_mode": org.dispatch_mode,
        "location_retention_days": org.location_retention_days,
    }
    if payload.auto_assign_enabled is not None:
        org.auto_assign_enabled = payload.auto_assign_enabled
        if payload.auto_assign_enabled and payload.dispatch_mode is None:
            org.dispatch_mode = "ai_auto"
    if payload.dispatch_mode is not None:
        org.dispatch_mode = payload.dispatch_mode
        org.auto_assign_enabled = payload.dispatch_mode == "ai_auto"
    if payload.location_retention_days is not None:
        org.location_retention_days = payload.location_retention_days
    after = {
        "auto_assign_enabled": org.auto_assign_enabled,
        "dispatch_mode": org.dispatch_mode,
        "location_retention_days": org.location_retention_days,
    }
    await write_audit_log(
        db,
        org_id=org.id,
        actor_id=user.id,
        actor_role=user.role,
        action="org.settings.update",
        resource_type="organisation",
        resource_id=org.id,
        before_state=before,
        after_state=after,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    set_org_auto_paused(org.id, not (org.auto_assign_enabled and org.dispatch_mode == "ai_auto"))
    return {"id": org.id, **after}


@router.get("/users")
async def list_users(user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_permission(user.role, "users:read")
    stmt = select(User)
    if user.role != "super_admin":
        stmt = stmt.where(User.org_id == user.org_id)
    res = await db.execute(stmt)
    out = []
    for u in res.scalars().all():
        roles = await get_user_roles(db, u.id)
        out.append(
            {
                "id": u.id,
                "org_id": u.org_id,
                "email": u.email,
                "full_name": u.full_name,
                "phone_masked": mask_phone(decrypt_pii(u.phone_enc)),
                "roles": roles,
                "is_active": u.is_active,
                "mfa_enabled": u.mfa_enabled,
            }
        )
    return out




@router.post("/users", status_code=201)
async def create_user(
    payload: UserCreate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "users:manage")
    if payload.role not in ROLES:
        raise HTTPException(status_code=400, detail="Invalid role")
    if payload.role == "super_admin" and user.role != "super_admin":
        raise HTTPException(status_code=403, detail="Only super_admin can assign super_admin role")

    target_org = payload.org_id if (user.role == "super_admin" and payload.org_id) else user.org_id
    new_u = User(
        org_id=target_org,
        email=payload.email.lower().strip(),
        full_name=payload.full_name,
        phone_enc=encrypt_pii(payload.phone),
        password_hash=hash_password(payload.password),
        mfa_enabled=payload.mfa_enabled,
    )
    db.add(new_u)
    await db.flush()

    role_res = await db.execute(select(Role).where(Role.org_id == target_org, Role.name == payload.role))
    role_obj = role_res.scalar_one_or_none()
    if not role_obj:
        role_obj = Role(org_id=target_org, name=payload.role)
        db.add(role_obj)
        await db.flush()
    db.add(UserRole(org_id=target_org, user_id=new_u.id, role_id=role_obj.id))

    if payload.role == "rider":
        db.add(Rider(org_id=target_org, user_id=new_u.id, on_shift=False, status="offline"))

    await write_audit_log(
        db,
        org_id=target_org,
        actor_id=user.id,
        actor_role=user.role,
        action="user.create",
        resource_type="user",
        resource_id=new_u.id,
        after_state={"email": new_u.email, "role": payload.role},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"id": new_u.id, "email": new_u.email, "org_id": target_org, "role": payload.role}


@router.patch("/users/{target_user_id}/role")
async def change_user_role(
    target_user_id: str,
    payload: RoleChangeRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "users:manage")
    if payload.role not in ROLES:
        raise HTTPException(status_code=400, detail="Invalid role")
    if payload.role == "super_admin" and user.role != "super_admin":
        raise HTTPException(status_code=403, detail="Only super_admin can grant super_admin")

    res = await db.execute(select(User).where(User.id == target_user_id))
    target = res.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    assert_same_org(user.role, user.org_id, target.org_id)

    old_roles = await get_user_roles(db, target.id)
    existing = await db.execute(select(UserRole).where(UserRole.user_id == target.id))
    for ur in existing.scalars().all():
        await db.delete(ur)

    role_res = await db.execute(select(Role).where(Role.org_id == target.org_id, Role.name == payload.role))
    role_obj = role_res.scalar_one_or_none()
    if not role_obj:
        role_obj = Role(org_id=target.org_id, name=payload.role)
        db.add(role_obj)
        await db.flush()
    db.add(UserRole(org_id=target.org_id, user_id=target.id, role_id=role_obj.id))

    await write_audit_log(
        db,
        org_id=target.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="permission.change",
        resource_type="user",
        resource_id=target.id,
        before_state={"roles": old_roles},
        after_state={"roles": [payload.role]},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"user_id": target.id, "role": payload.role}


@router.get("/vehicles")
async def list_vehicles(user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_permission(user.role, "vehicles:read")
    stmt = select(Vehicle)
    if user.role != "super_admin":
        stmt = stmt.where(Vehicle.org_id == user.org_id)
    res = await db.execute(stmt)
    return [
        {
            "id": v.id,
            "plate_number": v.plate_number,
            "vehicle_type": v.vehicle_type,
            "capacity_kg": v.capacity_kg,
            "capacity_vol": v.capacity_vol,
            "cold_chain": v.cold_chain,
        }
        for v in res.scalars().all()
    ]


@router.post("/vehicles", status_code=201)
async def create_vehicle(
    payload: VehicleCreate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "vehicles:manage")
    v = Vehicle(
        org_id=user.org_id,
        plate_number=payload.plate_number,
        vehicle_type=payload.vehicle_type,
        capacity_kg=payload.capacity_kg,
        capacity_vol=payload.capacity_vol,
        cold_chain=payload.cold_chain,
        base_fare_inr=payload.base_fare_inr,
        cost_per_km_inr=payload.cost_per_km_inr,
        cost_per_min_inr=payload.cost_per_min_inr,
    )
    db.add(v)
    await db.flush()
    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="vehicle.create",
        resource_type="vehicle",
        resource_id=v.id,
        after_state={"plate_number": v.plate_number, "cold_chain": v.cold_chain},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"id": v.id, "plate_number": v.plate_number, "cold_chain": v.cold_chain}


@router.get("/riders")
async def list_riders(user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if user.role == "rider":
        stmt = select(Rider).where(Rider.user_id == user.id)
    else:
        require_permission(user.role, "users:read")
        stmt = select(Rider)
        if user.role != "super_admin":
            stmt = stmt.where(Rider.org_id == user.org_id)
    res = await db.execute(stmt)
    out = []
    for r in res.scalars().all():
        u_res = await db.execute(select(User).where(User.id == r.user_id))
        u = u_res.scalar_one_or_none()
        v = None
        if r.vehicle_id:
            v_res = await db.execute(select(Vehicle).where(Vehicle.id == r.vehicle_id))
            v = v_res.scalar_one_or_none()
        out.append(
            {
                "id": r.id,
                "user_id": r.user_id,
                "name": u.full_name if u else "Rider",
                "on_shift": r.on_shift,
                "status": r.status,
                "trust_score": r.trust_score,
                "cod_cap": r.cod_cap,
                "current_cod": r.current_cod,
                "shift_hours_limit": r.shift_hours_limit,
                "shift_started_at": r.shift_started_at.isoformat() if r.shift_started_at else None,
                "last_lat": r.last_lat,
                "last_lng": r.last_lng,
                "last_ping_at": r.last_ping_at.isoformat() if r.last_ping_at else None,
                "vehicle": {
                    "id": v.id,
                    "plate_number": v.plate_number,
                    "vehicle_type": v.vehicle_type,
                    "capacity_kg": v.capacity_kg,
                    "capacity_vol": v.capacity_vol,
                    "cold_chain": v.cold_chain,
                }
                if v
                else None,
            }
        )
    return out




@router.post("/riders/shift")
async def toggle_shift(
    payload: RiderShiftRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if user.role != "rider" or not user.rider_id:
        raise HTTPException(status_code=403, detail="Only riders can toggle their shift")
    res = await db.execute(select(Rider).where(Rider.id == user.rider_id))
    rider = res.scalar_one()
    before = {"on_shift": rider.on_shift, "status": rider.status}
    rider.on_shift = payload.on_shift
    rider.status = "available" if payload.on_shift else "offline"
    rider.shift_started_at = datetime.now(timezone.utc) if payload.on_shift else None
    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="rider.shift",
        resource_type="rider",
        resource_id=rider.id,
        before_state=before,
        after_state={"on_shift": rider.on_shift, "status": rider.status},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"rider_id": rider.id, "on_shift": rider.on_shift, "status": rider.status, "location_sharing": rider.on_shift}


@router.post("/riders/apply", status_code=201)
async def apply_as_rider(
    payload: RiderApplicationCreate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Customer submits a rider application; admin approves before rider role/rows are created."""
    if user.role == "rider":
        raise HTTPException(status_code=409, detail="Already registered as a rider")
    existing = (
        await db.execute(
            select(RiderApplication).where(RiderApplication.user_id == user.id, RiderApplication.status == "pending")
        )
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="You already have a pending rider application")

    app_row = RiderApplication(
        org_id=user.org_id,
        user_id=user.id,
        vehicle_type=payload.vehicle_type,
        plate_number=payload.plate_number,
        capacity_kg=payload.capacity_kg,
        capacity_vol=payload.capacity_vol,
        cold_chain=payload.cold_chain,
        license_number=payload.license_number,
        status="pending",
    )
    db.add(app_row)
    await db.flush()
    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="rider.apply",
        resource_type="rider_application",
        resource_id=app_row.id,
        after_state={"vehicle_type": app_row.vehicle_type, "plate_number": app_row.plate_number},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"id": app_row.id, "status": app_row.status, "vehicle_type": app_row.vehicle_type, "plate_number": app_row.plate_number}


@router.get("/riders/applications")
async def list_rider_applications(user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_permission(user.role, "users:manage")
    stmt = select(RiderApplication)
    if user.role != "super_admin":
        stmt = stmt.where(RiderApplication.org_id == user.org_id)
    rows = (await db.execute(stmt.order_by(RiderApplication.created_at.desc()))).scalars().all()
    return [
        {
            "id": a.id,
            "user_id": a.user_id,
            "vehicle_type": a.vehicle_type,
            "plate_number": a.plate_number,
            "capacity_kg": a.capacity_kg,
            "cold_chain": a.cold_chain,
            "status": a.status,
            "created_at": a.created_at.isoformat(),
        }
        for a in rows
    ]


@router.post("/riders/applications/{app_id}/approve")
async def approve_rider_application(
    app_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "users:manage")
    app_row = (await db.execute(select(RiderApplication).where(RiderApplication.id == app_id))).scalar_one_or_none()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    assert_same_org(user.role, user.org_id, app_row.org_id)
    if app_row.status != "pending":
        raise HTTPException(status_code=409, detail=f"Application is already {app_row.status}")

    # Assign rider role (replaces customer role so primary role resolves cleanly to rider)
    old_roles = (await db.execute(select(UserRole).where(UserRole.user_id == app_row.user_id))).scalars().all()
    for ur in old_roles:
        await db.delete(ur)
    rider_role = (await db.execute(select(Role).where(Role.org_id == app_row.org_id, Role.name == "rider"))).scalar_one_or_none()
    if not rider_role:
        rider_role = Role(org_id=app_row.org_id, name="rider")
        db.add(rider_role)
        await db.flush()
    db.add(UserRole(org_id=app_row.org_id, user_id=app_row.user_id, role_id=rider_role.id))

    vehicle = Vehicle(
        org_id=app_row.org_id,
        plate_number=app_row.plate_number,
        vehicle_type=app_row.vehicle_type,
        capacity_kg=app_row.capacity_kg,
        capacity_vol=app_row.capacity_vol,
        cold_chain=app_row.cold_chain,
    )
    db.add(vehicle)
    await db.flush()

    rider = Rider(
        org_id=app_row.org_id,
        user_id=app_row.user_id,
        vehicle_id=vehicle.id,
        on_shift=False,
        status="offline",
        last_lat=12.9716,
        last_lng=77.5946,
    )
    db.add(rider)
    app_row.status = "approved"
    app_row.reviewed_by = user.id
    app_row.reviewed_at = datetime.now(timezone.utc)
    await db.flush()

    await write_audit_log(
        db,
        org_id=app_row.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="rider.application.approve",
        resource_type="rider_application",
        resource_id=app_row.id,
        after_state={"rider_id": rider.id, "vehicle_id": vehicle.id, "status": "approved"},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"status": "approved", "rider_id": rider.id, "vehicle_id": vehicle.id}


@router.post("/riders/applications/{app_id}/reject")
async def reject_rider_application(
    app_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "users:manage")
    app_row = (await db.execute(select(RiderApplication).where(RiderApplication.id == app_id))).scalar_one_or_none()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    assert_same_org(user.role, user.org_id, app_row.org_id)
    app_row.status = "rejected"
    app_row.reviewed_by = user.id
    app_row.reviewed_at = datetime.now(timezone.utc)
    await write_audit_log(
        db,
        org_id=app_row.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="rider.application.reject",
        resource_type="rider_application",
        resource_id=app_row.id,
        after_state={"status": "rejected"},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"status": "rejected", "id": app_row.id}


@router.post("/riders/enroll-user", status_code=201)
async def enroll_user_as_rider(
    payload: RiderEnrollUserRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Enroll an existing org user (e.g. staff/dispatcher) directly as a Fleet Rider."""
    require_permission(user.role, "users:manage")
    target = (await db.execute(select(User).where(User.id == payload.user_id))).scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    assert_same_org(user.role, user.org_id, target.org_id)

    existing_rider = (await db.execute(select(Rider).where(Rider.user_id == target.id))).scalar_one_or_none()
    if existing_rider:
        raise HTTPException(status_code=409, detail="User is already enrolled as a Fleet Rider")

    veh = Vehicle(
        org_id=target.org_id,
        plate_number=payload.plate_number.strip().upper(),
        vehicle_type=payload.vehicle_type,
        capacity_kg=payload.capacity_kg,
        capacity_vol=payload.capacity_vol,
        cold_chain=payload.cold_chain,
    )
    db.add(veh)
    await db.flush()

    rider = Rider(
        org_id=target.org_id,
        user_id=target.id,
        vehicle_id=veh.id,
        on_shift=False,
        status="offline",
        last_lat=12.9716,
        last_lng=77.5946,
    )
    db.add(rider)

    rider_role = (await db.execute(select(Role).where(Role.org_id == target.org_id, Role.name == "rider"))).scalar_one_or_none()
    if not rider_role:
        rider_role = Role(org_id=target.org_id, name="rider")
        db.add(rider_role)
        await db.flush()

    if payload.switch_to_rider:
        existing_links = (await db.execute(select(UserRole).where(UserRole.user_id == target.id))).scalars().all()
        for lnk in existing_links:
            await db.delete(lnk)
        await db.flush()
        db.add(UserRole(org_id=target.org_id, user_id=target.id, role_id=rider_role.id))
        target.token_version += 1
    else:
        has_rider = (
            await db.execute(select(UserRole).where(UserRole.user_id == target.id, UserRole.role_id == rider_role.id))
        ).scalar_one_or_none()
        if not has_rider:
            db.add(UserRole(org_id=target.org_id, user_id=target.id, role_id=rider_role.id))

    await db.flush()
    await write_audit_log(
        db,
        org_id=target.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="rider.enroll_user",
        resource_type="rider",
        resource_id=rider.id,
        after_state={
            "user_id": target.id,
            "email": target.email,
            "vehicle_type": veh.vehicle_type,
            "plate_number": veh.plate_number,
            "switch_to_rider": payload.switch_to_rider,
        },
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "rider_id": rider.id,
        "user_id": target.id,
        "vehicle_id": veh.id,
        "plate_number": veh.plate_number,
        "switched_to_rider": payload.switch_to_rider,
    }


@router.get("/orgs/settings")
async def get_org_settings(user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_permission(user.role, "users:read")
    org = (await db.execute(select(Organisation).where(Organisation.id == user.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organisation not found")
    return {
        "id": org.id,
        "name": org.name,
        "auto_assign_enabled": org.auto_assign_enabled,
        "dispatch_mode": org.dispatch_mode,
        "location_retention_days": org.location_retention_days,
    }


@router.get("/customers")
async def list_customers(user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_permission(user.role, "users:read")
    from app.models import Order
    from app.security import decrypt_pii, mask_phone

    stmt = select(User)
    if user.role != "super_admin":
        stmt = stmt.where(User.org_id == user.org_id)
    users = (await db.execute(stmt)).scalars().all()
    out = []
    for u in users:
        roles = await get_user_roles(db, u.id)
        if "customer" not in roles:
            continue
        ords = (await db.execute(select(Order).where(Order.customer_id == u.id))).scalars().all()
        out.append(
            {
                "id": u.id,
                "full_name": u.full_name,
                "email": u.email,
                "phone_masked": mask_phone(decrypt_pii(u.phone_enc)),
                "order_count": len(ords),
                "delivered_count": sum(1 for o in ords if o.status == "DELIVERED"),
                "is_active": u.is_active,
            }
        )
    return out


@router.post("/riders/{rider_id}/cod/deposit", status_code=201)
async def submit_cod_deposit(
    rider_id: str,
    payload: CodDepositRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rider = (await db.execute(select(Rider).where(Rider.id == rider_id))).scalar_one_or_none()
    if not rider:
        raise HTTPException(status_code=404, detail="Rider not found")
    assert_same_org(user.role, user.org_id, rider.org_id)
    if user.role == "rider" and user.rider_id != rider.id:
        raise HTTPException(status_code=403, detail="Riders can only deposit their own COD cash")
    if user.role not in ("rider", "admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Not permitted to submit COD deposit")

    dep = CodDeposit(
        org_id=rider.org_id,
        rider_id=rider.id,
        amount=payload.amount,
        reference_note=payload.reference_note,
        status="pending",
        submitted_by=user.id,
    )
    db.add(dep)
    await db.flush()
    await write_audit_log(
        db,
        org_id=rider.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="cod.deposit.submit",
        resource_type="cod_deposit",
        resource_id=dep.id,
        after_state={"rider_id": rider.id, "amount": payload.amount},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"id": dep.id, "rider_id": rider.id, "amount": dep.amount, "status": dep.status}


@router.get("/riders/cod/deposits")
async def list_cod_deposits(user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if user.role == "rider":
        stmt = select(CodDeposit).where(CodDeposit.rider_id == user.rider_id)
    else:
        require_permission(user.role, "users:read")
        stmt = select(CodDeposit)
        if user.role != "super_admin":
            stmt = stmt.where(CodDeposit.org_id == user.org_id)
    rows = (await db.execute(stmt.order_by(CodDeposit.created_at.desc()))).scalars().all()
    return [
        {
            "id": d.id,
            "rider_id": d.rider_id,
            "amount": d.amount,
            "reference_note": d.reference_note,
            "status": d.status,
            "created_at": d.created_at.isoformat(),
        }
        for d in rows
    ]


@router.post("/riders/cod/deposits/{deposit_id}/approve")
async def approve_cod_deposit(
    deposit_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "users:manage")
    dep = (await db.execute(select(CodDeposit).where(CodDeposit.id == deposit_id))).scalar_one_or_none()
    if not dep:
        raise HTTPException(status_code=404, detail="COD deposit not found")
    assert_same_org(user.role, user.org_id, dep.org_id)
    if dep.status != "pending":
        raise HTTPException(status_code=409, detail=f"Deposit already {dep.status}")

    rider = (await db.execute(select(Rider).where(Rider.id == dep.rider_id))).scalar_one()
    before_cod = rider.current_cod
    rider.current_cod = round(max(0.0, rider.current_cod - dep.amount), 2)
    dep.status = "approved"
    dep.reviewed_by = user.id
    dep.reviewed_at = datetime.now(timezone.utc)

    db.add(
        CodLedger(
            org_id=rider.org_id,
            rider_id=rider.id,
            order_id=None,
            amount=-dep.amount,
            entry_type="settled",
            verified_by=user.id,
        )
    )
    await write_audit_log(
        db,
        org_id=rider.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="cod.deposit.approve",
        resource_type="cod_deposit",
        resource_id=dep.id,
        before_state={"current_cod": before_cod},
        after_state={"current_cod": rider.current_cod, "settled_amount": dep.amount},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"id": dep.id, "status": "approved", "rider_id": rider.id, "new_current_cod": rider.current_cod}


@router.post("/riders/cod/deposits/{deposit_id}/reject")
async def reject_cod_deposit(
    deposit_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "users:manage")
    dep = (await db.execute(select(CodDeposit).where(CodDeposit.id == deposit_id))).scalar_one_or_none()
    if not dep:
        raise HTTPException(status_code=404, detail="COD deposit not found")
    assert_same_org(user.role, user.org_id, dep.org_id)
    dep.status = "rejected"
    dep.reviewed_by = user.id
    dep.reviewed_at = datetime.now(timezone.utc)
    await db.commit()
    return {"id": dep.id, "status": "rejected"}
