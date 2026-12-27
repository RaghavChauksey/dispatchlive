import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    AuthUser,
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    get_user_roles,
)
from app.db import get_db
from app.models import Device, Organisation, Rider, Role, StaffInvite, User, UserRole
from app.rbac import ROLES, assert_same_org, require_permission
from app.schemas import (
    DeviceBindRequest,
    InviteRegisterRequest,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    StaffInviteCreate,
    TokenResponse,
)
from app.security import encrypt_pii, hash_password, verify_password
from app.services.audit import write_audit_log

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _hash_invite_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


@router.post("/register", response_model=TokenResponse, status_code=201)
async def register(payload: RegisterRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Public signup ALWAYS creates a customer. Ignores any role field sent by the client."""
    email = payload.email.lower().strip()
    role_name = "customer"  # NEVER trust client-supplied role

    existing = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists. Please sign in.")

    org = (await db.execute(select(Organisation).order_by(Organisation.created_at.asc()))).scalars().first()
    if not org:
        org = Organisation(name="Metro Express Delivery", slug="metro-express", auto_assign_enabled=False, location_retention_days=30)
        db.add(org)
        await db.flush()
        for rname in ROLES:
            db.add(Role(org_id=org.id, name=rname))
        await db.flush()

    role_obj = (await db.execute(select(Role).where(Role.org_id == org.id, Role.name == role_name))).scalar_one_or_none()
    if not role_obj:
        role_obj = Role(org_id=org.id, name=role_name)
        db.add(role_obj)
        await db.flush()

    user = User(
        org_id=org.id,
        email=email,
        full_name=payload.full_name.strip(),
        phone_enc=encrypt_pii(payload.phone) if payload.phone else None,
        password_hash=hash_password(payload.password),
        is_active=True,
    )
    db.add(user)
    await db.flush()
    db.add(UserRole(org_id=org.id, user_id=user.id, role_id=role_obj.id))

    access = create_access_token(user, [role_name], device_id=payload.device_uid)
    refresh = create_refresh_token(user, device_id=payload.device_uid)

    await write_audit_log(
        db,
        org_id=org.id,
        actor_id=user.id,
        actor_role=role_name,
        action="auth.register",
        resource_type="user",
        resource_id=user.id,
        after_state={"email": email, "role": role_name, "ignored_client_role": payload.role},
        ip_address=request.client.host if request.client else None,
        device_id=payload.device_uid,
    )
    await db.commit()

    return TokenResponse(
        access_token=access,
        refresh_token=refresh,
        user={
            "id": user.id,
            "org_id": user.org_id,
            "email": user.email,
            "full_name": user.full_name,
            "role": role_name,
            "roles": [role_name],
            "mfa_enabled": user.mfa_enabled,
        },
    )


@router.post("/invites", status_code=201)
async def create_staff_invite(
    payload: StaffInviteCreate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Admin/super_admin creates a single-use staff invite (random token stored SHA-256 hashed)."""
    require_permission(user.role, "users:manage")
    raw_token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=payload.expires_hours)
    invite = StaffInvite(
        org_id=user.org_id,
        email=payload.email.lower().strip(),
        role_name=payload.role,
        token_hash=_hash_invite_token(raw_token),
        expires_at=expires_at,
        created_by=user.id,
    )
    db.add(invite)
    await db.flush()
    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="auth.invite.create",
        resource_type="staff_invite",
        resource_id=invite.id,
        after_state={"email": invite.email, "role": invite.role_name, "expires_at": expires_at.isoformat()},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "id": invite.id,
        "email": invite.email,
        "role": invite.role_name,
        "invite_token": raw_token,  # Returned once only; DB stores SHA-256 hash
        "expires_at": expires_at.isoformat(),
    }


@router.post("/register-invite", response_model=TokenResponse, status_code=201)
async def register_with_invite(payload: InviteRegisterRequest, request: Request, db: AsyncSession = Depends(get_db)):
    clean_token = "".join(payload.invite_token.split())
    token_hash = _hash_invite_token(clean_token)
    invite = (await db.execute(select(StaffInvite).where(StaffInvite.token_hash == token_hash))).scalar_one_or_none()
    if not invite:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid invite token")
    if invite.used_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Invite token has already been used")
    exp = invite.expires_at if invite.expires_at.tzinfo else invite.expires_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) > exp:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Invite token has expired")

    existing = (await db.execute(select(User).where(User.email == invite.email))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="User already exists for this invite email")

    role_obj = (await db.execute(select(Role).where(Role.org_id == invite.org_id, Role.name == invite.role_name))).scalar_one_or_none()
    if not role_obj:
        role_obj = Role(org_id=invite.org_id, name=invite.role_name)
        db.add(role_obj)
        await db.flush()

    user = User(
        org_id=invite.org_id,
        email=invite.email,
        full_name=payload.full_name.strip(),
        phone_enc=encrypt_pii(payload.phone) if payload.phone else None,
        password_hash=hash_password(payload.password),
        is_active=True,
    )
    db.add(user)
    await db.flush()
    db.add(UserRole(org_id=invite.org_id, user_id=user.id, role_id=role_obj.id))
    if invite.role_name == "rider":
        from app.models import Vehicle

        veh = Vehicle(
            org_id=invite.org_id,
            plate_number=f"QR-{user.id[:6].upper()}",
            vehicle_type="ev_scooter",
            capacity_kg=30.0,
            capacity_vol=0.4,
            cold_chain=False,
        )
        db.add(veh)
        await db.flush()
        db.add(
            Rider(
                org_id=invite.org_id,
                user_id=user.id,
                vehicle_id=veh.id,
                on_shift=False,
                status="offline",
                last_lat=12.9716,
                last_lng=77.5946,
            )
        )
    invite.used_at = datetime.now(timezone.utc)

    access = create_access_token(user, [invite.role_name], device_id=payload.device_uid)
    refresh = create_refresh_token(user, device_id=payload.device_uid)

    await write_audit_log(
        db,
        org_id=invite.org_id,
        actor_id=user.id,
        actor_role=invite.role_name,
        action="auth.register_invite",
        resource_type="user",
        resource_id=user.id,
        after_state={"email": user.email, "role": invite.role_name, "invite_id": invite.id},
        ip_address=request.client.host if request.client else None,
        device_id=payload.device_uid,
    )
    await db.commit()

    return TokenResponse(
        access_token=access,
        refresh_token=refresh,
        user={
            "id": user.id,
            "org_id": user.org_id,
            "email": user.email,
            "full_name": user.full_name,
            "role": invite.role_name,
            "roles": [invite.role_name],
            "mfa_enabled": user.mfa_enabled,
        },
    )


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(User).where(User.email == payload.email.lower().strip()))
    user = res.scalar_one_or_none()
    if not user or user.deleted_at is not None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "USER_NOT_FOUND", "message": "Account not found. Please register to continue."},
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is deactivated")
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_PASSWORD", "message": "Incorrect password. Please try again."},
        )

    roles = await get_user_roles(db, user.id)
    primary_role = roles[0] if roles else "customer"
    device_id = payload.device_uid

    if primary_role == "rider" and device_id:
        rider_res = await db.execute(select(Rider).where(Rider.user_id == user.id))
        rider = rider_res.scalar_one_or_none()
        if rider:
            # Enforce one active bound device per rider
            rider.active_device_id = device_id
            prev_devs = await db.execute(select(Device).where(Device.user_id == user.id, Device.is_active == True))  # noqa: E712
            for d in prev_devs.scalars().all():
                if d.device_uid != device_id:
                    d.is_active = False
            dev_res = await db.execute(select(Device).where(Device.user_id == user.id, Device.device_uid == device_id))
            dev = dev_res.scalar_one_or_none()
            if dev:
                dev.is_active = True
                dev.last_seen_at = datetime.now(timezone.utc)
            else:
                db.add(
                    Device(
                        org_id=user.org_id,
                        user_id=user.id,
                        device_uid=device_id,
                        platform=payload.platform,
                        is_active=True,
                    )
                )

    access = create_access_token(user, roles, device_id=device_id)
    refresh = create_refresh_token(user, device_id=device_id)

    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=primary_role,
        action="auth.login",
        resource_type="user",
        resource_id=user.id,
        ip_address=request.client.host if request.client else None,
        device_id=device_id,
    )
    await db.commit()

    return TokenResponse(
        access_token=access,
        refresh_token=refresh,
        user={
            "id": user.id,
            "org_id": user.org_id,
            "email": user.email,
            "full_name": user.full_name,
            "role": primary_role,
            "roles": roles,
            "mfa_enabled": user.mfa_enabled,
        },
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_tokens(payload: RefreshRequest, db: AsyncSession = Depends(get_db)):
    decoded = decode_token(payload.refresh_token)
    if decoded.get("token_use") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token required")
    user_id = decoded.get("sub")
    res = await db.execute(select(User).where(User.id == user_id, User.is_active == True))  # noqa: E712
    user = res.scalar_one_or_none()
    if not user or int(decoded.get("tv", 0)) != user.token_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token revoked")
    roles = await get_user_roles(db, user.id)
    device_id = decoded.get("device_id")
    return TokenResponse(
        access_token=create_access_token(user, roles, device_id=device_id),
        refresh_token=create_refresh_token(user, device_id=device_id),
        user={
            "id": user.id,
            "org_id": user.org_id,
            "email": user.email,
            "full_name": user.full_name,
            "role": roles[0] if roles else "customer",
            "roles": roles,
        },
    )


@router.get("/me")
async def me(user: AuthUser = Depends(get_current_user)):
    return {
        "id": user.id,
        "org_id": user.org_id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "roles": user.roles,
        "rider_id": user.rider_id,
        "device_id": user.device_id,
    }


@router.post("/device/bind")
async def bind_device(
    payload: DeviceBindRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    prev_devs = await db.execute(select(Device).where(Device.user_id == user.id, Device.is_active == True))  # noqa: E712
    for d in prev_devs.scalars().all():
        d.is_active = False

    dev = Device(
        org_id=user.org_id,
        user_id=user.id,
        device_uid=payload.device_uid,
        platform=payload.platform,
        push_token=payload.push_token,
        is_active=True,
    )
    db.add(dev)
    if user.rider_id:
        rider_res = await db.execute(select(Rider).where(Rider.id == user.rider_id))
        rider = rider_res.scalar_one_or_none()
        if rider:
            rider.active_device_id = payload.device_uid

    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="device.bind",
        resource_type="device",
        resource_id=payload.device_uid,
        ip_address=request.client.host if request.client else None,
        device_id=payload.device_uid,
    )
    await db.commit()
    return {"status": "bound", "device_uid": payload.device_uid}


@router.post("/logout")
async def logout(
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(User).where(User.id == user.id))
    db_user = res.scalar_one()
    db_user.token_version += 1
    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="auth.logout",
        resource_type="user",
        resource_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"status": "logged_out"}


@router.post("/remote-logout/{target_user_id}")
async def remote_logout(
    target_user_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "auth:remote_logout")
    res = await db.execute(select(User).where(User.id == target_user_id))
    target = res.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    assert_same_org(user.role, user.org_id, target.org_id)

    target.token_version += 1
    rider_res = await db.execute(select(Rider).where(Rider.user_id == target.id))
    rider = rider_res.scalar_one_or_none()
    if rider:
        rider.active_device_id = None
        rider.on_shift = False
        rider.status = "offline"

    await write_audit_log(
        db,
        org_id=target.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="auth.remote_logout",
        resource_type="user",
        resource_id=target.id,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"status": "revoked", "user_id": target.id}
