# DispatchLive

Multi-user live delivery dispatch platform backend designed for AWS (ECS Fargate, RDS PostgreSQL + PostGIS, ElastiCache Redis, Cognito, S3, CloudFront + WAF) with a full local Docker Compose stack and internal Python dispatch engine. Built to connect with a Flutter client UI.

## Project Layout

- `backend/` — FastAPI async API + WebSocket hub, SQLAlchemy 2 + Alembic migrations (PostGIS, partitioning, Row-Level Security, append-only audit logs), Cognito-compatible JWT auth, RBAC + ownership guards, delivery state machine, proof of delivery, live location tracking, geofencing, reports, privacy export/delete, GPS simulator, seed script, and pytest suite.
- `dispatch/` — Internal Python pickup-and-delivery AI/ML microservice with a locally-trained `GradientBoostingRegressor` artifact (`dispatch/model/rider_ranker.joblib`, trained via `dispatch/train_model.py`).
- `web/` — Unified React + TypeScript + Vite UI with Material 3-inspired design tokens, light/dark mode, and a role switcher covering **Customer**, **Delivery Rider**, and **Admin / Dispatcher** (manual + AI auto-allotment + unified decision logs).
- `infra/terraform/` — Modular Terraform for VPC, RDS PostgreSQL+PostGIS, ElastiCache Redis, Cognito, S3, ECS Fargate + ALB, CloudFront + WAF, Secrets Manager, and CloudWatch alarms (`dev` and `prod` environments).
- `loadtest/` — k6 script simulating 500 riders pinging every 5 s (`p95 < 300 ms`).
- `docs/` — Architecture, ERD, Permission Matrix, Security Threat Model, AWS Cost Estimate, and Runbook.

## Quick Start (Docker Compose)

```bash
cp .env.example .env
docker compose up --build -d
docker compose exec api alembic upgrade head
docker compose exec api python -m scripts.seed
docker compose exec api python -m scripts.gps_simulator --base-url http://localhost:8000
```

- Web UI (Customer / Rider / Admin): `http://localhost:5173`
- API & OpenAPI docs: `http://localhost:8000/docs`
- WebSocket live feed: `ws://localhost:8000/ws/live?token=<access_token>`
- Dispatch engine health: `http://localhost:8001/healthz`
- AI/ML model metadata: `http://localhost:8000/api/v1/dispatch/model-info`

## Local Run Without Docker (Backend)

```bash
cd backend
pip install -r requirements.txt
set DATABASE_URL=sqlite+aiosqlite:///./dispatchlive.db
set REDIS_ENABLED=false
python -m scripts.seed
uvicorn app.main:app --reload --port 8000
```

## Demo Accounts (Seeded by `scripts/seed.py`)

Demo accounts are **for local development only** — never run `scripts/seed.py` in production. Set `SEED_DEMO_PASSWORD` before seeding, and keep local passwords in gitignored `DEMO_CREDENTIALS.txt`.

```bash
export SEED_DEMO_PASSWORD="<your-local-dev-password>"
python -m scripts.seed
```

Roles seeded: `super_admin`, `admin`, `dispatcher`, `rider1`..`rider10`, `customer1`..`customer5`, `auditor` (`<role>@dispatchlive.local`).

## Simulated Channels Note

Push notifications (**FCM**), **SMS** (SNS), and **email** (SES) are currently **simulated** — they persist to the `notifications` table with `status="sent_simulated"` and are delivered live inside the app UI/WebSocket only. No external SMS/email/FCM messages are sent yet.

## Run Tests

```bash
cd backend
pytest -v --cov=app
```

Load test (requires k6):
```bash
k6 run -e BASE_URL=http://localhost:8000 loadtest/k6_location_pings.js
```

## Deploy to AWS (Terraform)

```bash
cd infra/terraform/envs/dev
terraform init
terraform plan
terraform apply
```

For a low-cost demo deployment on a single EC2 instance instead of ECS + Multi-AZ RDS + NAT + WAF, use:
```bash
docker compose -f docker-compose.single-ec2.yml up --build -d
```

See [docs/COST.md](docs/COST.md) before applying production infrastructure.
