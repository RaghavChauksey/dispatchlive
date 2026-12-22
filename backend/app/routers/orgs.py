from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user, get_user_roles
from app.db import get_db
from app.models import Organisation, Rider, Role, User, UserRole, Vehicle
from app.rbac import ROLES, assert_same_org, require_permission
from app.schemas import OrgCreate, OrgSettingsUpdate, RiderShiftRequest, RoleChangeRequest, UserCreate, VehicleCreate
from app.security import encrypt_pii, hash_password, mask_phone, decrypt_pii
from app.services.audit import write_audit_log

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
