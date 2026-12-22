# DispatchLive AI/ML Dispatch Strategy & Honest Evaluation Protocol

> **IMPORTANT**: Current metrics on `hgb-dispatch-v2.0-1m` (`R² = 0.9819`, `MAE = 1.823`, ETA `MAE = 2.121 min`) were measured on **synthetic data** generated from our own formulas plus noise. They confirm the **training/serving pipeline works end-to-end**, **NOT real-world delivery accuracy**. Never report synthetic test metrics as real-world accuracy.

## Deployment Strategy (Local Train + In-Container Serve)
- **Train locally on CPU** (`dispatch/train_model.py`, `$0` SageMaker training bill).
- **Serve inside the existing `dispatch` container** on ECS/EC2 (`$0` extra SageMaker endpoint bill, `< 5 ms` inference).
- When real outcomes accumulate, export real deliveries and retrain the exact same pipeline.

## Why OR-Tools Should Be the Core Optimizer (Next Phase)
- Current engine (`dispatch/engine.py`) is **greedy**: it picks one order at a time and assigns the highest-scored rider. It cannot jointly optimize multiple nearby orders heading the same way (`pickup 1 -> pickup 2 -> drop 2 -> drop 1`).
- Target architecture: **OR-Tools Pickup-and-Delivery VRP** enforces all hard constraints (capacity, dimensions, cold-chain, closed box, COD cap, shift, deadlines) and minimizes total cost.
- **ML's proper role**: supply predicted travel times, acceptance probability, and lateness risk to the solver — never bypass hard feasibility rules.

## Real-World Evaluation Protocol (Mandatory Before Promoting a Model)
1. **Time-based split only**: train on older orders, evaluate on newer unseen orders (never random split).
2. **ETA model metrics**:
   - Report **MAE**, **P90 absolute error**, and **bias** (mean signed error).
   - Compare against two non-ML baselines: (a) **routing API ETA** and (b) **constant-speed straight-line ETA**.
   - **Ship gate**: if the ML model does not beat the routing API ETA on holdout orders, do not ship it.
3. **Acceptance model metrics**:
   - **AUC**, **Brier score**, **calibration plot** (verify "80% likely" accepts ~80% of the time), and **top-1 hit rate** ("did the top-ranked rider accept?").
4. **System metrics (matter most)**:
   - On-time %, average delivery time, pickup wait time
   - Cost per delivery, km per delivery, orders per rider-hour
   - Reassign rate, admin override rate, fallback rate
   - **Constraint violations (must always be 0)**
5. **Strategy replay & shadow mode**:
   - Replay the same logged/simulated order stream through **greedy**, **OR-Tools**, and **OR-Tools + ML**.
   - Run new models in **shadow mode** (logging predictions without deciding) before promoting them.

## Modes Available to Admins
1. **Manual Allotment** — Admin/dispatcher picks any eligible rider and assigns manually.
2. **AI/ML Suggest (Human-in-the-loop)** — Model ranks candidates with explainable reasons and a "why not others?" list of rejected riders.
3. **AI/ML Auto-Allot** — One-click (or `dispatch_mode = "ai_auto"`) allotment that assigns pending orders and logs every decision.

Every mode writes to `dispatch_decision_logs` and immutable `audit_logs`.
