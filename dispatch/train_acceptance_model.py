"""Train & evaluate a real-data rider acceptance-probability model (Phase 4).

Reads real `dispatch_offers` rows (status in {'accepted', 'rejected', 'expired'}) from
the configured SQLite/Postgres DB. Uses a chronological time-based split (older offers
train, newer offers evaluate) and reports:
  - ROC AUC
  - Brier score
  - 5-bin calibration table (mean predicted vs empirical accept rate)
  - Top-1 hit rate (how often the first offer attempt was accepted)

Refuses honestly to train or claim accuracy when fewer than 20 real offer outcomes exist.

Usage:
    python dispatch/train_acceptance_model.py --db backend/dispatchlive.db
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score


MODEL_DIR = Path(__file__).resolve().parent / "model"


def _load_real_offers_sqlite(db_path: Path) -> list[dict[str, Any]]:
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    rows = cur.execute(
        """
        SELECT id, order_id, rider_id, attempt_number, status, predicted_score,
               confidence, eta_minutes, created_at
        FROM dispatch_offers
        WHERE status IN ('accepted', 'rejected', 'expired')
        ORDER BY created_at ASC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _calibration_bins(y_true: np.ndarray, y_prob: np.ndarray, n_bins: int = 5) -> list[dict[str, Any]]:
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    out = []
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (y_prob >= lo) & (y_prob < hi if i < n_bins - 1 else y_prob <= hi)
        if int(mask.sum()) == 0:
            continue
        out.append({
            "bin": f"{lo:.1f}-{hi:.1f}",
            "count": int(mask.sum()),
            "mean_pred": round(float(y_prob[mask].mean()), 3),
            "actual_rate": round(float(y_true[mask].mean()), 3),
        })
    return out


def train_acceptance(db_path: Path, min_rows: int = 20) -> dict[str, Any]:
    rows = _load_real_offers_sqlite(db_path)
    counts = {
        "total_decided_offers": len(rows),
        "accepted": sum(1 for r in rows if r["status"] == "accepted"),
        "rejected": sum(1 for r in rows if r["status"] == "rejected"),
        "expired": sum(1 for r in rows if r["status"] == "expired"),
    }
    if len(rows) < min_rows:
        return {
            "status": "insufficient_real_offers",
            "data_origin": "real-offers",
            "counts": counts,
            "min_required": min_rows,
            "ship_recommended": False,
            "message": f"Collect at least {min_rows} real accepted/rejected/expired rider offers before training.",
        }

    X = np.array(
        [
            [
                float(r["attempt_number"] or 1),
                float(r["eta_minutes"] or 20.0),
                float(r["confidence"] if r["confidence"] is not None else 0.7),
                float(r["predicted_score"] if r["predicted_score"] is not None else 70.0),
            ]
            for r in rows
        ],
        dtype=float,
    )
    y = np.array([1 if r["status"] == "accepted" else 0 for r in rows], dtype=int)
    if len(set(y.tolist())) < 2:
        return {
            "status": "single_class_only",
            "data_origin": "real-offers",
            "counts": counts,
            "ship_recommended": False,
            "message": "Need both accepted and rejected/expired offers to fit a classifier.",
        }

    split_idx = max(1, min(len(rows) - 1, int(round(len(rows) * 0.75))))
    X_tr, X_te = X[:split_idx], X[split_idx:]
    y_tr, y_te = y[:split_idx], y[split_idx:]

    clf = LogisticRegression(random_state=42)
    clf.fit(X_tr, y_tr)
    p_te = clf.predict_proba(X_te)[:, 1]

    attempt1 = [r for r in rows[split_idx:] if int(r["attempt_number"] or 1) == 1]
    top1_hit = (
        round(sum(1 for r in attempt1 if r["status"] == "accepted") / max(1, len(attempt1)), 3)
        if attempt1
        else None
    )

    auc = round(float(roc_auc_score(y_te, p_te)), 4) if len(set(y_te.tolist())) > 1 else None
    brier = round(float(brier_score_loss(y_te, p_te)), 4)
    artifact_path = MODEL_DIR / "acceptance_model.joblib"
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump({"version": "logreg-accept-v1-real", "data_origin": "real-offers", "model": clf}, artifact_path)

    return {
        "status": "trained_time_split",
        "data_origin": "real-offers",
        "counts": counts,
        "train_rows": split_idx,
        "test_rows": len(rows) - split_idx,
        "roc_auc": auc,
        "brier_score": brier,
        "top1_hit_rate": top1_hit,
        "calibration_bins": _calibration_bins(y_te, p_te),
        "artifact": str(artifact_path),
        "trained_at": datetime.now(timezone.utc).isoformat(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Train real-data acceptance-probability model from dispatch_offers.")
    parser.add_argument("--db", type=Path, default=Path("backend/dispatchlive.db"))
    parser.add_argument("--min-rows", type=int, default=20)
    args = parser.parse_args()
    print(json.dumps(train_acceptance(args.db, min_rows=args.min_rows), indent=2))


if __name__ == "__main__":
    main()
