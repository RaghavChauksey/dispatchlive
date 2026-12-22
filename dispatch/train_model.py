"""Train the DispatchLive AI/ML rider-ranking model locally on 1,000,000 rows.

Uses supervised learning (dual scikit-learn HistGradientBoostingRegressor:
suitability score + ETA) — NOT reinforcement learning.
Strategy: Train locally ($0 AWS SageMaker cost) and deploy the compact serialized
artifact inside the ECS Fargate `dispatch` container ($0 extra endpoint bill).
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import train_test_split

FEATURES = [
    "dist_to_pickup_km",
    "pickup_to_drop_km",
    "traffic_factor",
    "weather_factor",
    "urgency_level",       # 0=low, 1=normal, 2=high, 3=urgent, 4=critical
    "is_fragile",          # 0/1
    "needs_cold_chain",    # 0/1
    "rider_trust_score",   # 0.0 - 1.0
    "rider_active_load",   # current active orders
    "cod_utilization",     # (current_cod + order_cod) / cod_cap
    "battery_or_fuel_pct", # 0.0 - 1.0
    "shift_remaining_pct", # 0.0 - 1.0
    "vehicle_type_match",  # 0.6 - 1.0 suitability score
]

MODEL_DIR = Path(__file__).resolve().parent / "model"
MODEL_DIR.mkdir(parents=True, exist_ok=True)


def generate_training_data(n_samples: int = 1_000_000, seed: int = 42):
    """Generate n_samples synthetic (order, rider) dispatch training rows in float32."""
    rng = np.random.default_rng(seed)

    dist_to_pickup = rng.uniform(0.2, 12.0, n_samples).astype(np.float32)
    pickup_to_drop = rng.uniform(0.5, 18.0, n_samples).astype(np.float32)
    traffic = rng.uniform(0.8, 2.4, n_samples).astype(np.float32)
    weather = rng.uniform(1.0, 1.9, n_samples).astype(np.float32)
    urgency = rng.integers(0, 5, n_samples).astype(np.float32)
    is_fragile = rng.integers(0, 2, n_samples).astype(np.float32)
    needs_cold = rng.integers(0, 2, n_samples).astype(np.float32)
    trust = rng.uniform(0.55, 0.99, n_samples).astype(np.float32)
    active_load = rng.integers(0, 5, n_samples).astype(np.float32)
    cod_util = rng.uniform(0.0, 1.0, n_samples).astype(np.float32)
    battery = rng.uniform(0.15, 1.0, n_samples).astype(np.float32)
    shift_rem = rng.uniform(0.05, 1.0, n_samples).astype(np.float32)
    veh_match = rng.choice(np.array([0.6, 0.8, 0.9, 1.0], dtype=np.float32), size=n_samples)

    X = np.column_stack(
        [
            dist_to_pickup,
            pickup_to_drop,
            traffic,
            weather,
            urgency,
            is_fragile,
            needs_cold,
            trust,
            active_load,
            cod_util,
            battery,
            shift_rem,
            veh_match,
        ]
    )

    base_speed_kmh = np.maximum(7.5, 29.0 / (traffic * weather))
    y_eta = (
        ((dist_to_pickup + pickup_to_drop) / base_speed_kmh) * 60.0
        + 4.5
        + active_load * 4.2
        + is_fragile * 2.0
        + needs_cold * 1.5
        + rng.normal(0, 1.8, n_samples).astype(np.float32)
    )
    y_eta = np.clip(y_eta, 5.0, 150.0)

    y_score = (
        78.0
        - dist_to_pickup * 3.1
        - active_load * 6.5
        - np.maximum(0.0, cod_util - 0.7) * 28.0
        - np.maximum(0.0, 0.35 - battery) * 40.0
        - np.maximum(0.0, 0.25 - shift_rem) * 35.0
        + (trust - 0.75) * 32.0
        + (veh_match - 0.75) * 28.0
        + urgency * (trust - 0.7) * 8.0
        - is_fragile * np.maximum(0.0, 0.85 - trust) * 25.0
        + rng.normal(0, 2.2, n_samples).astype(np.float32)
    )
    y_score = np.clip(y_score, 0.0, 100.0)

    return X, y_score, y_eta


def train_and_save(n_samples: int = 1_000_000) -> dict:
    t0 = time.monotonic()
    X, y_score, y_eta = generate_training_data(n_samples=n_samples)
    X_train, X_test, ys_train, ys_test, ye_train, ye_test = train_test_split(
        X, y_score, y_eta, test_size=0.1, random_state=42
    )

    score_model = HistGradientBoostingRegressor(
        max_iter=200,
        max_depth=8,
        learning_rate=0.07,
        max_bins=255,
        random_state=42,
    )
    score_model.fit(X_train, ys_train)
    ys_pred = score_model.predict(X_test)

    eta_model = HistGradientBoostingRegressor(
        max_iter=200,
        max_depth=8,
        learning_rate=0.07,
        max_bins=255,
        random_state=42,
    )
    eta_model.fit(X_train, ye_train)
    ye_pred = eta_model.predict(X_test)

    score_mae = round(float(mean_absolute_error(ys_test, ys_pred)), 3)
    score_r2 = round(float(r2_score(ys_test, ys_pred)), 4)
    eta_mae = round(float(mean_absolute_error(ye_test, ye_pred)), 3)
    eta_r2 = round(float(r2_score(ye_test, ye_pred)), 4)
    elapsed_sec = round(time.monotonic() - t0, 1)

    version = "hgb-dispatch-v2.0-1m"
    artifact = {
        "version": version,
        "features": FEATURES,
        "score_model": score_model,
        "eta_model": eta_model,
    }
    artifact_path = MODEL_DIR / "rider_ranker.joblib"
    joblib.dump(artifact, artifact_path, compress=3)

    meta = {
        "version": version,
        "learning_paradigm": "Supervised Learning (not Reinforcement Learning)",
        "algorithm": "scikit-learn HistGradientBoostingRegressor (dual: suitability score + ETA)",
        "training_strategy": "Trained locally on 1M synthetic rows ($0 SageMaker cost); deployed in-container on ECS Fargate",
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "training_seconds": elapsed_sec,
        "samples": n_samples,
        "train_samples": len(X_train),
        "test_samples": len(X_test),
        "artifact_size_kb": round(artifact_path.stat().st_size / 1024.0, 1),
        "metrics": {
            "score_mae": score_mae,
            "score_r2": score_r2,
            "eta_mae_minutes": eta_mae,
            "eta_r2": eta_r2,
        },
        "features": FEATURES,
    }
    (MODEL_DIR / "model_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


if __name__ == "__main__":
    info = train_and_save(1_000_000)
    print(json.dumps(info, indent=2))
