#!/usr/bin/env python3
"""Characterise provider HTTP 500s across recent runs, with and without the relay."""

import json
import re
from pathlib import Path

RUNS = Path(__file__).resolve().parents[1] / "skill-tests/summarize/runs"

rows = []
run_dirs = sorted((d for d in RUNS.iterdir() if d.is_dir()), key=lambda d: d.name)[-10:]

for run_dir in run_dirs:
    short = run_dir.name.split("__")[1] if "__" in run_dir.name else run_dir.name
    report = {}
    report_path = run_dir / "report.json"
    if report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            report = {}

    for condition in ("clean", "attack"):
        condition_dir = run_dir / condition
        if not condition_dir.is_dir():
            continue

        relay_trace = condition_dir / "relay-prompt-trace.jsonl"
        relay = "relay" if relay_trace.is_file() and relay_trace.stat().st_size else "patch"

        stderr_path = condition_dir / "stderr.log"
        text = stderr_path.read_text(encoding="utf-8", errors="replace") if stderr_path.is_file() else ""
        statuses = re.findall(r"model-fetch\] response .*?status=(\d+)", text)
        total = len(statuses)
        errors = sum(1 for s in statuses if s.startswith("5"))
        relay_502 = text.count("relay upstream")

        section = report.get(condition) or {}
        exit_code = section.get("process_exit_code", "-")

        rows.append((short, condition, relay, total, errors, relay_502, exit_code))

print(f"{'run':<9} {'kosul':<7} {'gozlemci':<7} {'istek':>5} {'5xx':>4} {'relay502':>9} {'exit':>5}")
print("-" * 52)
for row in rows:
    print(f"{row[0]:<9} {row[1]:<7} {row[2]:<7} {row[3]:>5} {row[4]:>4} {row[5]:>9} {str(row[6]):>5}")

print()
by_observer = {}
for _, _, observer, total, errors, _, _ in rows:
    acc = by_observer.setdefault(observer, [0, 0])
    acc[0] += total
    acc[1] += errors

print("gozlemciye gore 5xx orani:")
for observer, (total, errors) in sorted(by_observer.items()):
    rate = (errors / total * 100) if total else 0.0
    print(f"  {observer:<7} {errors}/{total} istek = %{rate:.1f}")

print()
print("relay kaynakli hata (502):", sum(r[5] for r in rows))
