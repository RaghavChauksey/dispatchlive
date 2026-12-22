# Security & Privacy Threat Model — DispatchLive

## Threat Model Summary

| Threat | Impact | Mitigations |
|---|---|---|
| **Spoofed GPS / Replay** | Fake arrivals, fraudulent PoD, duplicate ping storms | Deduplicate by `(rider_id, seq)`; require active shift & bound device ID; detect speed jumps and flag `delivered_far_from_drop` anomalies beyond 50 m geofence; keep server receive timestamp separate from client `recorded_at`. |
| **Token Theft / Session Replay** | Unauthorized dispatch or tracking | Short-lived JWT access tokens (30 m), rotating refresh tokens, Cognito groups/MFA option for admins & dispatchers, single active device binding per rider, instant remote logout via token version / revocation list. |
| **IDOR (Insecure Direct Object Reference)** | Customer or rider reads others' orders/PII/GPS | Deny-by-default RBAC + server-side ownership checks on every endpoint + PostgreSQL Row-Level Security (`app.current_org_id`) as defense in depth. Automated IDOR test suite verifies 403 responses. |
| **Privilege Escalation** | Rider promotes self to admin/dispatcher | Role claims come strictly from signed server/Cognito token and DB `user_roles`; client role fields are ignored and rejected; role changes require `admin`/`super_admin` and are recorded in `audit_logs`. |
| **Audit Log Tampering** | Covering up unauthorized actions | `REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs` for app DB role + PostgreSQL `BEFORE UPDATE OR DELETE` trigger raising exception + ORM/API immutability guard. |
| **Injection / DoS / Abuse** | SQLi, credential stuffing, webhook spam | SQLAlchemy parameterized queries only; Pydantic v2 strict input validation; Redis sliding-window rate limiter; AWS WAF rate limits & managed rules; strict CORS allowlist; security headers (`HSTS`, `X-Content-Type-Options`, `X-Frame-Options`). |
| **Secrets Exposure** | Compromised DB/JWT/S3 credentials | No secrets committed in code; AWS Secrets Manager in cloud environments; masked PII in structured JSON logs; private S3 bucket with short-lived pre-signed URLs. |

## Privacy & Location Consent Controls
- **On-shift tracking only**: GPS ingestion rejects pings when `rider.on_shift == false`.
- **Visible indicator**: Rider mobile app displays a persistent "Location sharing is ON" banner while on shift.
- **Customer tracking cutoff**: Customers only see the assigned rider's coordinates while order status is `ACCEPTED`, `ARRIVED_PICKUP`, `PICKED_UP`, `IN_TRANSIT`, or `ARRIVED_DROP`. Access stops immediately at `DELIVERED`, `FAILED`, or `CANCELLED`.
- **Retention policy**: Raw `location_pings` older than `org.location_retention_days` (default 30 days) can be purged via `POST /api/v1/privacy/retention/purge` (scheduled daily job in production).
- **PII protection**: Phone numbers and pickup/drop addresses are encrypted at rest (Fernet/AES-128-CBC+HMAC in app layer + AWS KMS on RDS/S3) and masked in logs.
- **Data subject rights**: `GET /api/v1/privacy/export` and `DELETE /api/v1/privacy/me` support customer data export and erasure (anonymizing PII while preserving accounting/audit integrity).

## CI Security Gates
- `bandit` (SAST for Python backend & dispatch engine)
- `pip-audit` (Python dependency vulnerabilities)
- `npm audit` (web dashboard dependency vulnerabilities)
- `trivy` (container image vulnerability scanning; fails on HIGH/CRITICAL)
