# DispatchLive AI/ML Dispatch Strategy: Local Training vs AWS SageMaker

## Decision
**Train locally on your device** (`dispatch/train_model.py`) and **deploy the serialized model artifact inside the existing ECS Fargate `dispatch` container** (no dedicated SageMaker endpoint).

## Why This Is Cheaper & Better

| Approach | Training Cost | Monthly Hosting Cost | Latency | Maintenance |
|---|---|---|---|---|
| **Local train + ECS in-container (Selected)** | **$0** (runs in ~3 s on laptop CPU) | **$0 extra** (runs inside existing `dispatch` container) | **< 5 ms** in-process | Simple joblib artifact, versioned in Git/S3 |
| AWS SageMaker Training + Real-time Endpoint | ~$0.50–$5 / run | **~$50–$120 / mo** (`ml.m5.large` / `ml.t2.medium`) | ~25–80 ms network hop | IAM, endpoint monitoring, drift jobs |
| SageMaker Serverless Inference | ~$0.50–$5 / run | ~$5–$25 / mo | Cold starts 2–6 s | Extra deployment pipeline |

> When order volume grows to millions of events per month with real historical labels, keep the exact same `dispatch/train_model.py` script and move training to a scheduled AWS Batch/EC2 Spot job that uploads `rider_ranker.joblib` to S3. The `dispatch` service downloads it on startup with zero architecture changes.

## Model Architecture
- **Learning Paradigm**: **Supervised Learning** (NOT Reinforcement Learning).
- **Algorithm**: Dual `scikit-learn` `HistGradientBoostingRegressor` trained on **1,000,000 synthetic `(order, rider)` rows** (`900,000` train / `100,000` test, **41.3 s**, **621.9 KB** artifact).
  1. **Suitability Score (0–100)**: `R² = 0.9819`, `MAE = 1.823`.
  2. **ETA Regressor (minutes)**: `R² = 0.9942`, `MAE = 2.121 min`.
- **Safety Guardrails**: Hard business constraints (on-shift, cold-chain, weight/volume capacity, COD cap, fragile trust >= 0.75, shift limit) are enforced **deterministically before ML scoring**, so the model can never break operational rules.

## Modes Available to Admins
1. **Manual Allotment** — Admin/dispatcher clicks any eligible rider on an order and assigns manually.
2. **AI/ML Suggest (Human-in-the-loop)** — Model ranks candidates with explainable "why" reasons and a "why not others?" list of rejected riders; admin approves or edits.
3. **AI/ML Auto-Allot** — One-click (or automatic org policy `dispatch_mode = "ai_auto"`) allotment that picks the top ML-scored rider for every pending order.

## Audit & Allocation Log
Every allocation across all three modes writes an immutable record to `dispatch_decision_logs` **and** `audit_logs`:
- Mode (`manual` | `ai_auto` | `ai_suggested_approved`)
- Model version (`hgb-dispatch-v2.0-1m`)
- Predicted suitability score & predicted ETA
- Ranked alternatives and rejected riders with exact reasons
- Feature snapshot used for the decision
- Actor (`admin`/`dispatcher` or `ai-engine`) and timestamp
