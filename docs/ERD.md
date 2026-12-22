# Entity-Relationship Diagram — DispatchLive

```mermaid
erDiagram
    ORGANISATIONS ||--o{ USERS : has
    ORGANISATIONS ||--o{ ROLES : defines
    ORGANISATIONS ||--o{ RIDERS : employs
    ORGANISATIONS ||--o{ VEHICLES : owns
    ORGANISATIONS ||--o{ ORDERS : manages
    ORGANISATIONS ||--o{ AUDIT_LOGS : logs
    ORGANISATIONS ||--o{ API_KEYS : issues

    USERS ||--o{ USER_ROLES : assigned
    ROLES ||--o{ USER_ROLES : grants
    USERS ||--o| RIDERS : profile
    USERS ||--o{ DEVICES : binds
    USERS ||--o{ ORDERS : customer_places
    USERS ||--o{ NOTIFICATIONS : receives

    VEHICLES ||--o{ RIDERS : assigned_to
    RIDERS ||--o{ ASSIGNMENTS : receives
    RIDERS ||--o{ LOCATION_PINGS : streams
    RIDERS ||--o{ COD_LEDGER : settles

    ORDERS ||--o{ ORDER_ITEMS : contains
    ORDERS ||--o{ ASSIGNMENTS : tracks
    ORDERS ||--o{ STATUS_EVENTS : transitions
    ORDERS ||--o{ PROOFS_OF_DELIVERY : verified_by
    ORDERS ||--o{ COD_LEDGER : records

    ORGANISATIONS {
        string id PK
        string name
        string slug UK
        bool auto_assign_enabled
        int location_retention_days
        datetime created_at
    }
    USERS {
        string id PK
        string org_id FK
        string email UK
        string full_name
        string phone_enc
        string password_hash
        bool is_active
        bool mfa_enabled
        datetime deleted_at
    }
    ROLES {
        string id PK
        string org_id FK
        string name
    }
    USER_ROLES {
        string id PK
        string org_id FK
        string user_id FK
        string role_id FK
    }
    VEHICLES {
        string id PK
        string org_id FK
        string plate_number
        string vehicle_type
        float capacity_kg
        float capacity_vol
        bool cold_chain
    }
    RIDERS {
        string id PK
        string org_id FK
        string user_id FK
        string vehicle_id FK
        bool on_shift
        string status
        float trust_score
        float cod_cap
        float current_cod
        float shift_hours_limit
        string active_device_id
        datetime last_ping_at
    }
    DEVICES {
        string id PK
        string org_id FK
        string user_id FK
        string device_uid
        string platform
        string push_token
        bool is_active
        datetime last_seen_at
    }
    ORDERS {
        string id PK
        string org_id FK
        string customer_id FK
        string assigned_rider_id FK
        string status
        string pickup_address_enc
        float pickup_lat
        float pickup_lng
        string drop_address_enc
        float drop_lat
        float drop_lng
        float weight_kg
        float volume_m3
        bool fragile
        bool temp_control
        string urgency
        float cod_amount
        bool cod_collected
        string otp_hash
        bool anomaly_flag
        datetime sla_due_at
    }
    ORDER_ITEMS {
        string id PK
        string org_id FK
        string order_id FK
        string sku
        string description
        int quantity
        float weight_kg
    }
    ASSIGNMENTS {
        string id PK
        string org_id FK
        string order_id FK
        string rider_id FK
        string assigned_by FK
        string status
        string reason
        datetime assigned_at
    }
    STATUS_EVENTS {
        string id PK
        string org_id FK
        string order_id FK
        string from_status
        string to_status
        string actor_id FK
        string device_id
        float lat
        float lng
        string reason
        datetime created_at
    }
    LOCATION_PINGS {
        string id PK
        string org_id FK
        string rider_id FK
        int seq
        float lat
        float lng
        float accuracy_m
        float speed_mps
        float heading
        float battery_pct
        datetime recorded_at
    }
    PROOFS_OF_DELIVERY {
        string id PK
        string org_id FK
        string order_id FK
        string proof_type
        string s3_key
        string otp_verified
        bool cod_confirmed
        float lat
        float lng
        bool far_from_drop_anomaly
        datetime created_at
    }
    COD_LEDGER {
        string id PK
        string org_id FK
        string rider_id FK
        string order_id FK
        float amount
        string entry_type
        string verified_by FK
        datetime created_at
    }
    NOTIFICATIONS {
        string id PK
        string org_id FK
        string user_id FK
        string channel
        string event_type
        string destination_masked
        string status
        datetime created_at
    }
    AUDIT_LOGS {
        string id PK
        string org_id FK
        string actor_id
        string actor_role
        string action
        string resource_type
        string resource_id
        json before_state
        json after_state
        string ip_address
        string device_id
        datetime created_at
    }
    API_KEYS {
        string id PK
        string org_id FK
        string name
        string key_hash
        bool is_active
        datetime created_at
    }
```

## Indexes & Partitioning (PostgreSQL + PostGIS)
- `(org_id, status)` B-tree index on `orders`
- `GIST (geom)` spatial indexes on `orders` (pickup/drop) and `location_pings`
- `(rider_id, recorded_at)` composite B-tree index on `location_pings`
- Unique `(rider_id, seq)` constraint on `location_pings` for idempotent ingestion
- `location_pings` is range-partitioned by day (`recorded_at`) in `0001_initial_schema.py`
- Row-Level Security (RLS) enabled on every tenant-scoped table using `current_setting('app.current_org_id', true)`
