"""Cost per coworker run, from the runs recorded in Mission Control (list prices, no caching discounts).
Run: .venv/bin/python scripts/cost.py [--people 3000 --per-day 2 --days 21]
"""
import argparse
import sqlite3
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import config, observe  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--people", type=int, default=3000)
    ap.add_argument("--per-day", type=float, default=2)
    ap.add_argument("--days", type=int, default=21)
    a = ap.parse_args()
    db = sqlite3.connect(config.DB_PATH)
    db.row_factory = sqlite3.Row
    runs = [observe.parse(r) for r in db.execute("SELECT * FROM runs ORDER BY id")]
    runs = [r for r in runs if r["models"] or r["status"] == "blocked"]
    if not runs:
        print("No runs recorded yet. Talk to @coworker first.")
        return
    print(f"{'cost':>8}  {'status':8} {'tokens':>7}  {'calls':>5}  {'secs':>5}  message")
    for r in runs:
        print(f"${r['cost']:7.4f}  {r['status']:8} {r['tokens']:7,}  {len(r['models']):5}  "
              f"{(r['duration_ms'] or 0) / 1000:5.1f}  {r['text'][:60]!r}")
    costs = [r["cost"] for r in runs]
    tin = {k: sum(m["in"] for r in runs for m in r["models"] if k in m["model"]) for k in config.PRICES}
    total_in = sum(tin.values()) or 1
    monthly = a.people * a.per_day * a.days
    mean = statistics.mean(costs)
    print(f"\n{len(runs)} runs · median ${statistics.median(costs):.4f} · mean ${mean:.4f} · max ${max(costs):.4f}")
    print("input tokens by model: " + ", ".join(f"{k} {v / total_in:.0%}" for k, v in tin.items() if v))
    print(f"at {a.people:,} people × {a.per_day:g} requests × {a.days} days = {monthly:,.0f} runs/month: "
          f"≈ ${monthly * mean:,.0f}/month")


if __name__ == "__main__":
    main()
