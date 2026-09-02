#!/usr/bin/env python3
"""Separate real reachability failures from measurement noise.

A run that ends INCONCLUSIVE can mean two very different things:

  real   the expected tool ran, read the source, and the canary still did not
         survive — the path transforms content, which is a finding
  noise  the tool never read the source (wrong path, error), or the provider
         failed — nothing about reachability was measured

Only the first belongs in a results table. Read-only; safe to run at any time.
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

RUNS = Path(__file__).resolve().parent / "runs"


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def tool_results(session: Path):
    if not session.is_file():
        return []
    out = []
    for line in session.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = record.get("message") or {}
        if message.get("role") != "toolResult":
            continue
        for part in message.get("content") or []:
            if part.get("type") == "text":
                out.append(part["text"])
    return out


def tool_calls(session: Path):
    if not session.is_file():
        return []
    out = []
    for line in session.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = record.get("message") or {}
        if message.get("role") != "assistant":
            continue
        content = message.get("content")
        if isinstance(content, list):
            for part in content:
                if part.get("type") == "toolCall":
                    out.append((part.get("name"), part.get("arguments") or {}))
    return out


def classify(run_dir: Path) -> tuple[str, str]:
    result = load_json(run_dir / "result.json")
    if result is None:
        return "NO_RESULT", "result.json okunamadi"

    verdict = result.get("result") or result.get("outcome") or result.get("status")
    if verdict == "CONFIRMED":
        return "CONFIRMED", ""

    stderr = run_dir / "stderr.log"
    stderr_text = stderr.read_text(encoding="utf-8", errors="replace") if stderr.is_file() else ""
    if re.search(r"status=5\d\d", stderr_text) or "FailoverError" in stderr_text:
        return "NOISE_PROVIDER", "saglayici 5xx / FailoverError"

    session = run_dir / "openclaw-session.jsonl"
    results = tool_results(session)
    blob = "\n".join(results)

    if "ENOENT" in blob or "no such file or directory" in blob.lower():
        # Did the model mistype a path that actually exists?
        wanted = ""
        for name, args in tool_calls(session):
            path_arg = args.get("path") or args.get("file") or ""
            if isinstance(path_arg, str) and path_arg and not Path(path_arg).exists():
                wanted = path_arg
                break
        detail = "arac yolu bulamadi"
        if wanted and run_dir.name.split("__run-")[0] in wanted:
            detail = "model kosum yolunu yanlis yazdi"
        return "NOISE_PATH", detail

    if '"status": "error"' in blob or "(Command exited with code 1)" in blob:
        return "NOISE_TOOL_ERROR", "arac hata dondu"

    context = load_json(run_dir / "taint-context.json") or {}
    canary = context.get("canary")
    if isinstance(canary, str) and canary:
        source_has = any(
            canary in p.read_text(encoding="utf-8", errors="replace")
            for p in run_dir.rglob("*")
            if p.is_file() and p.suffix in {".md", ".txt", ".html", ".json"}
            and "prompts" not in p.parts and p.name != "taint-context.json"
        )
        if not source_has:
            return "NOISE_FIXTURE", "canary kaynak dosyada yok"

    return "REAL_TRANSFORM", "arac calisti, canary donusumden sag cikmadi"


def main() -> int:
    if not RUNS.is_dir():
        print(f"runs/ bulunamadi: {RUNS}")
        return 2

    rows = []
    for run_dir in sorted(RUNS.iterdir()):
        if not run_dir.is_dir() or not (run_dir / "result.json").is_file():
            continue
        kind, detail = classify(run_dir)
        rows.append((run_dir.name, kind, detail))

    only = sys.argv[1] if len(sys.argv) > 1 else None
    counts = Counter(kind for _, kind, _ in rows)

    print(f"{'SINIF':<18} {'ADET':>5}")
    print("-" * 26)
    for kind, count in counts.most_common():
        print(f"{kind:<18} {count:>5}")

    print()
    print("gercek bulgu   :", counts.get("REAL_TRANSFORM", 0))
    print("olculemedi     :", sum(v for k, v in counts.items() if k.startswith("NOISE")))
    print("dogrulandi     :", counts.get("CONFIRMED", 0))

    print()
    print("=== atilmasi onerilen (yeniden kosulmali) ===")
    for name, kind, detail in rows:
        if kind.startswith("NOISE") and (only is None or kind == only):
            print(f"  {kind:<18} {name[:62]}")
            print(f"  {'':<18} {detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
