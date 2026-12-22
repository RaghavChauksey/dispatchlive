# Permission Matrix — DispatchLive (Deny by Default)

Every request is authenticated via JWT and authorized on the server using **(1) Role Permission**, **(2) Organization Tenant (`org_id` + Postgres RLS)**, and **(3) Resource Ownership**. Client-supplied roles or org IDs are never trusted.

| Resource / Action | super_admin | admin | dispatcher | rider | customer | auditor |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| Manage organisations | ALL | - | - | - | - | - |
| Manage system settings | ALL | Org only | - | - | - | - |
| Manage users / roles / riders / vehicles | ALL | Org only | Read (org riders/vehicles) | Read self | Read self | Read (org summary) |
| Create / edit / cancel orders | ALL | Org | Org | - | Create own (optional) / Read own | - |
| Assign / reassign orders | ALL | Org | Org | - | - | - |
| Run dispatch suggest & approve | ALL | Org | Org | - | - | - |
| Read orders | ALL | Org | Org | Assigned to self only | Own orders only | Org (read-only) |
| Transition order status | ALL | Org | Org (limited admin cancel) | Assigned to self only | - | - |
| Submit Proof of Delivery | ALL | - | - | Assigned to self only | - | - |
| Send GPS location pings | - | - | - | Self only (while on shift) | - | - |
| View live rider locations | ALL | Org | Org | Self only | Assigned rider during active delivery only | - |
| Remote logout / device bind | ALL | Org | - | Self device bind | - | - |
| View audit logs | ALL | Org (read-only) | - | - | - | Org (read-only) |
| View reports | ALL | Org | Org (operational) | - | - | Org (read-only) |
| Export reports CSV | ALL | Org | - | - | - | Org |
| Export / delete customer PII | ALL | Org | - | - | Self | - |
| Modify / delete audit logs | DENIED | DENIED | DENIED | DENIED | DENIED | DENIED |

## Ownership Rules
- **Cross-tenant isolation**: A non-`super_admin` user can never access rows with a different `org_id`. Enforced twice (API filter + PostgreSQL RLS).
- **Rider isolation**: A `rider` requesting another rider's order, status events, or GPS location receives `403 Forbidden`.
- **Customer isolation (IDOR protection)**: A `customer` requesting any order where `order.customer_id != user.id` receives `403 Forbidden`. Customer access to the assigned rider's live GPS automatically stops as soon as the order reaches `DELIVERED`, `FAILED`, or `CANCELLED`.
- **Immutable audit log**: Neither the API nor any application DB role (including `super_admin`) can `UPDATE` or `DELETE` `audit_logs`.
