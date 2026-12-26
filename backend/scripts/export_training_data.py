"""Export logged operational data for honest ML evaluation and retraining (Step 6).

Exports four tables from the configured DATABASE_URL (SQLite or Postgres):
  - dispatch_decision_logs
  - assignment_outcomes
  - status_events
  - location_pings

Outputs JSONL (full nested JSON snapshots preserved) and flat CSV files, plus a
`manifest.json` recording row counts and export timestamp.

Usage:
    python backend/scripts/export_training_data.py --out-dir ./exports/run_01
    python backend/scripts/export_training_data.py --out-dir ./exports/run_01 --org-id <uuid>
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db import AsyncSessionLocal  # noqa: E402
from app.models import AssignmentOutcome, DispatchDecisionLog, LocationPing, StatusEvent  # noqa: E402


def _iso(val: Any) -> Any:
    if isinstance(val, datetime):
        return val.isoformat()
    return val


def _row_to_dict(obj: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for col in obj.__table__.columns:
        out[col.name] = _iso(getattr(obj, col.name))
    return out


def _write_table_exports(out_dir: Path, name: str, rows: list[dict[str, Any]]) -> int:
    jsonl_path = out_dir / f"{name}.jsonl"
    csv_path = out_dir / f"{name}.csv"

    with jsonl_path.open("w", encoding="utf-8") as jf:
        for r in rows:
            jf.write(json.dumps(r, default=str) + "\n")

    if rows:
        fieldnames = list(rows[0].keys())
        with csv_path.open("w", encoding="utf-8", newline="") as cf:
            writer = csv.DictWriter(cf, fieldnames=fieldnames)
            writer.writeheader()
            for r in rows:
                flat = {
                    k: json.dumps(v, default=str) if isinstance(v, (dict, list)) else v
                    for k, v in r.items()
                }
                writer.writerow(flat)
    else:
        csv_path.write_text("", encoding="utf-8")
    return len(rows)


async def export_all(out_dir: Path, org_id: str | None = None, limit: int = 100_000) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    tables = [
        ("dispatch_decision_logs", DispatchDecisionLog, DispatchDecisionLog.created_at),
        ("assignment_outcomes", AssignmentOutcome, AssignmentOutcome.created_at),
        ("status_events", StatusEvent, StatusEvent.created_at),
        ("location_pings", LocationPing, LocationPing.recorded_at),
    ]
    counts: dict[str, int] = {}
    async with AsyncSessionLocal() as db:
        for name, model, order_col in tables:
            stmt = select(model).order_by(order_col.asc()).limit(limit)
            if org_id is not None and hasattr(model, "org_id"):
                stmt = stmt.where(model.org_id == org_id)
            items = list((await db.execute(stmt)).scalars().all())
            dict_rows = [_row_to_dict(item) for item in items]
            counts[name] = _write_table_exports(out_dir, name, dict_rows)

    manifest = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "org_id": org_id,
        "row_counts": counts,
        "note": (
            "Split by created_at (time-based split: train on older orders, evaluate on newer orders). "
            "Do NOT report synthetic test rows as real-world accuracy."
        ),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Export DispatchLive operational tables for ML evaluation.")
    parser.add_argument("--out-dir", type=Path, default=Path("exports/latest"), help="Output directory")
    parser.add_argument("--org-id", type=str, default=None, help="Optional org UUID filter")
    parser.add_argument("--limit", type=int, default=100_000, help="Max rows per table")
    args = parser.parse_args()
    manifest = asyncio.run(export_all(args.out_dir, org_id=args.org_id, limit=args.limit))
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
