# Operations Runbook — DispatchLive

## Health Endpoints
- `GET /healthz` — Liveness check (process healthy)
- `GET /readyz` — Readiness check (database + Redis connectivity)
- `GET /dispatch/healthz` (internal port `8001`) — Dispatch engine readiness

## Routine Operations
- **Database migrations**: `alembic upgrade head` (run before rolling out new API task definitions).
- **Seed demo environment**: `python -m scripts.seed` (idempotent; do not run against production).
- **Retention purge**: Call `POST /api/v1/privacy/retention/purge` daily via EventBridge scheduled task to remove raw `location_pings` older than `org.location_retention_days`.
- **Force remote logout**: `POST /api/v1/auth/remote-logout/{user_id}` (invalidates tokens and unbinds active device).

## Incident Response

### High API Latency (p95 > 300 ms)
1. Check CloudWatch ALB target response time and RDS CPU / active connections.
2. Confirm ECS autoscaling scaled out API tasks.
3. Verify Redis latency (latest GPS cache should avoid hitting Postgres for hot map polls).
4. Inspect slow queries with `pg_stat_statements`.

### Stale GPS Alerts Spike
1. Check WebSocket connection count and Redis pub/sub health.
2. Confirm riders are not hitting WAF/API rate limits (`429`).
3. Verify mobile app connectivity; queued pings will sync automatically once restored.

### Delivered-Far-From-Drop Anomaly
1. Review `GET /api/v1/orders/{id}` and proof-of-delivery photo/OTP/signature record.
2. Inspect `status_events` GPS point vs drop coordinates.
3. Cross-check `audit_logs` for manual status overrides.

### Rollback
1. Revert ECS service to the previous task definition revision via AWS Console/CLI.
2. Roll back Alembic migration only if backward-incompatible (`alembic downgrade -1`).
3. Run smoke tests against `/healthz`, `/readyz`, login, and order listing.
