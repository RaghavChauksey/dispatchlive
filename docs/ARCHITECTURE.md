# Architecture — DispatchLive

## High-Level System Diagram

```mermaid
flowchart LR
    subgraph Clients
        Web["Dispatcher / Admin / Customer Client (Flutter)"]
        Rider["Rider Mobile App (Flutter / Offline Queue)"]
        Sim["GPS Simulator"]
    end

    subgraph Edge["AWS Edge"]
        CF["CloudFront + WAF (TLS, Rate Limits, OWASP Rules)"]
    end

    subgraph VPC["AWS VPC"]
        ALB["Application Load Balancer (HTTPS / WSS)"]
        subgraph ECS["ECS Fargate (Autoscaling)"]
            API["API + WebSocket Service (FastAPI)"]
            DSP["Dispatch Engine Service (Python / OR-Tools)"]
        end
        RDS[("RDS PostgreSQL + PostGIS (Multi-AZ, RLS, Partitioned Pings)")]
        Redis[("ElastiCache Redis (Latest GPS, Pub/Sub, Rate Limit)")]
    end

    subgraph Managed["AWS Managed Services"]
        Cog["Cognito User Pools (Groups + MFA)"]
        S3[("S3 Private Bucket (PoD Photos & Signatures)")]
        SM["Secrets Manager"]
        Notif["SNS / SES / FCM Notifications"]
        CW["CloudWatch Logs, Metrics, Alarms & X-Ray/OTel"]
    end

    Web --> CF
    Rider --> CF
    Sim --> CF
    CF --> ALB
    ALB --> API
    API <--> DSP
    API <--> RDS
    API <--> Redis
    API --> Cog
    API --> S3
    API --> SM
    API --> Notif
    API --> CW
    Rider -. "Pre-signed PUT" .-> S3
```

## Key Flows

1. **Authentication & Tenant Isolation**: Clients authenticate against Cognito (or the local mock issuer in dev) and present JWT access tokens containing role groups and `org_id`. Every DB transaction sets `app.current_org_id` for PostgreSQL Row-Level Security (RLS) while the API layer enforces RBAC and ownership independently.
2. **Delivery State Machine**: `CREATED -> ASSIGNED -> ACCEPTED -> ARRIVED_PICKUP -> PICKED_UP -> IN_TRANSIT -> ARRIVED_DROP -> DELIVERED | FAILED | CANCELLED`. Invalid transitions return HTTP `409 Conflict`. `DELIVERED` requires proof of delivery (OTP, photo, or signature) and COD confirmation when `cod_amount > 0`.
3. **Live Location & WebSocket Fan-Out**: Riders batch GPS pings every 5–10 s (adaptive when stationary) queued in SQLite offline. API deduplicates on `(rider_id, seq)`, writes history to PostGIS (`location_pings` partitioned by day), updates latest position in Redis, checks 50 m geofence suggestions, and publishes authorized updates over WebSocket. Customers only receive updates while the order is actively out for delivery.
4. **Dispatch Optimization**: `POST /api/v1/dispatch/suggest` gathers open orders and on-shift riders with live Redis positions and calls the internal dispatch engine over HTTP. Suggested assignments include human-readable reasons and unassigned explanations; dispatchers approve/edit (or auto-assign per org setting).
5. **Immutable Audit Trail**: Every mutation, login, role change, and location view appends a row to `audit_logs`. `UPDATE` and `DELETE` are revoked at the PostgreSQL role level and blocked by triggers.
