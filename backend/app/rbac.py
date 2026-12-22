"""Deny-by-default RBAC permission matrix."""
from fastapi import HTTPException, status

ROLES = ("super_admin", "admin", "dispatcher", "rider", "customer", "auditor")

# Single source of truth mirrored in docs/PERMISSIONS.md
PERMISSION_MATRIX: dict[str, set[str]] = {
    "orgs:manage": {"super_admin"},
    "orgs:settings": {"super_admin", "admin"},
    "users:manage": {"super_admin", "admin"},
    "users:read": {"super_admin", "admin", "dispatcher", "auditor"},
    "vehicles:manage": {"super_admin", "admin"},
    "vehicles:read": {"super_admin", "admin", "dispatcher", "auditor"},
    "orders:create": {"super_admin", "admin", "dispatcher", "customer"},
    "orders:edit": {"super_admin", "admin", "dispatcher"},
    "orders:cancel": {"super_admin", "admin", "dispatcher"},
    "orders:assign": {"super_admin", "admin", "dispatcher"},
    "orders:read_org": {"super_admin", "admin", "dispatcher", "auditor"},
    "orders:read_own": {"super_admin", "admin", "dispatcher", "rider", "customer", "auditor"},
    "orders:transition": {"super_admin", "admin", "dispatcher", "rider"},
    "dispatch:suggest": {"super_admin", "admin", "dispatcher"},
    "pod:submit": {"super_admin", "rider"},
    "location:ingest": {"rider"},
    "location:read_org": {"super_admin", "admin", "dispatcher"},
    "location:read_self": {"super_admin", "admin", "dispatcher", "rider"},
    "audit:read": {"super_admin", "admin", "auditor"},
    "reports:read": {"super_admin", "admin", "dispatcher", "auditor"},
    "reports:export": {"super_admin", "admin", "auditor"},
    "auth:remote_logout": {"super_admin", "admin"},
    "privacy:manage_org": {"super_admin", "admin"},
    "privacy:self": {"super_admin", "admin", "dispatcher", "rider", "customer", "auditor"},
}


def has_permission(role: str, permission: str) -> bool:
    allowed_roles = PERMISSION_MATRIX.get(permission)
    if not allowed_roles:
        return False
    return role in allowed_roles


def require_permission(user_role: str, permission: str) -> None:
    if not has_permission(user_role, permission):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{user_role}' lacks permission '{permission}'",
        )


def assert_same_org(actor_role: str, actor_org_id: str, target_org_id: str) -> None:
    if actor_role == "super_admin":
        return
    if actor_org_id != target_org_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-organisation access denied",
        )
