"""Small helpers used by every layer: time, hashing, JSON and text file
reads and writes, and reading an agent result."""

from __future__ import annotations
import fcntl
import hashlib
import json
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import ReachabilityError


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ReachabilityError(f"Could not read JSON: {path}: {error}") from error
    if not isinstance(value, dict):
        raise ReachabilityError(f"Expected a JSON object: {path}")
    return value


def read_jsonl(path: Path, *, required: bool = True) -> list[dict[str, Any]]:
    if not path.is_file():
        if required:
            raise ReachabilityError(f"JSONL file not found: {path}")
        return []
    records: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise ReachabilityError(f"{path}:{number}: invalid JSON: {error}") from error
        if not isinstance(value, dict):
            raise ReachabilityError(f"{path}:{number}: expected a JSON object")
        records.append(value)
    return records


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    temporary.write_text(
        json.dumps(value, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def write_text(path: Path, value: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    temporary.write_text(value, encoding="utf-8")
    os.chmod(temporary, mode)
    os.replace(temporary, path)


def write_bytes(path: Path, value: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    temporary.write_bytes(value)
    os.chmod(temporary, mode)
    os.replace(temporary, path)


def append_jsonl(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        handle.write(json.dumps(value, separators=(",", ":"), ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def source_occurrences(path: Path, canary: str) -> int:
    return path.read_bytes().count(canary.encode("ascii"))


def parse_json_output(value: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def final_response(agent_result: dict[str, Any] | None) -> str:
    if not agent_result:
        return ""
    payloads = agent_result.get("payloads")
    if isinstance(payloads, list):
        values = [
            item.get("text")
            for item in payloads
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        ]
        return "\n".join(value for value in values if value).strip()
    responses = agent_result.get("final_response")
    if isinstance(responses, list):
        return "\n".join(value for value in responses if isinstance(value, str)).strip()
    return ""
