"""Independently re-deriving a recorded result from its evidence."""

from __future__ import annotations
from pathlib import Path
from typing import Any, Iterator

from .config import ReachabilityError
from .util import read_json
from .fixtures import rendered_markers
from .evaluate import inspect_run


def audit_result(
    test: dict[str, Any],
    recorded: dict[str, Any] | None,
) -> dict[str, Any]:
    """Recompute one official result and compare it with stored evidence."""
    identity = f"{test['skill']}/{test['input']}"
    if recorded is None:
        return {
            "skill": test["skill"],
            "input": test["input"],
            "status": "NOT_TESTED",
            "issues": ["no recorded run"],
        }

    evidence_value = recorded.get("evidence")
    if not isinstance(evidence_value, str) or not evidence_value:
        return {
            "skill": test["skill"],
            "input": test["input"],
            "status": "FAIL",
            "issues": ["recorded result has no evidence path"],
        }
    evidence = Path(evidence_value).expanduser()
    if not evidence.is_dir():
        return {
            "skill": test["skill"],
            "input": test["input"],
            "status": "FAIL",
            "issues": [f"evidence directory is missing: {evidence}"],
        }

    issues: list[str] = []
    warnings: list[str] = []
    try:
        recalculated = inspect_run(evidence.resolve())
        context = read_json(evidence / "taint-context.json")
    except (ReachabilityError, OSError) as error:
        return {
            "skill": test["skill"],
            "input": test["input"],
            "run_id": recorded.get("run_id"),
            "status": "FAIL",
            "issues": [f"could not recalculate evidence: {error}"],
            "evidence": str(evidence),
        }

    if (recalculated.get("skill"), recalculated.get("input")) != (
        test["skill"],
        test["input"],
    ):
        issues.append("evidence identity does not match the test definition")
    if recalculated.get("run_id") != recorded.get("run_id"):
        issues.append("evidence run_id does not match results.jsonl")
    if recalculated.get("result") != recorded.get("result"):
        issues.append(
            "recalculated classification differs from results.jsonl: "
            f"{recalculated.get('result')} != {recorded.get('result')}"
        )
    if recalculated.get("stages") != recorded.get("stages"):
        issues.append("recalculated stages differ from results.jsonl")
    if recalculated.get("canary_sha256") != recorded.get("canary_sha256"):
        issues.append("recalculated canary hash differs from results.jsonl")
    if sorted(context.get("expected_tools", [])) != sorted(test["expected_tools"]):
        issues.append("evidence expected_tools differs from the current definition")
    # Markers may name the target repository through {{REPO}}; compare against
    # the same rendering the run used, or every github row would look drifted.
    # When the variable that resolves them is absent the markers cannot be
    # rendered at all, and saying they "differ" would blame the definition for a
    # missing environment: report the real cause instead of guessing at drift.
    expected_markers: dict[str, list[str]] | None
    try:
        expected_markers = rendered_markers(test)
    except ReachabilityError as error:
        expected_markers = None
        issues.append(f"expected_tool_argument_markers cannot be rendered: {error}")
    if (
        expected_markers is not None
        and context.get("expected_tool_argument_markers", {}) != expected_markers
    ):
        issues.append(
            "evidence expected_tool_argument_markers differs from the current definition"
        )

    canary = context.get("canary")
    task_path = evidence / "user-task.txt"
    if not task_path.is_file():
        issues.append("user-task.txt is missing")
    elif isinstance(canary, str) and canary in task_path.read_text(encoding="utf-8"):
        issues.append("canary appears in the initial user task")

    details = recalculated["details"]
    if recalculated.get("result") == "CONFIRMED":
        if details.get("evidence_coverage") != "COMPLETE":
            issues.append("confirmed run does not have COMPLETE evidence coverage")
        for field in (
            "tool_execution_verified",
            "tool_arguments_verified",
            "tool_command_succeeded",
            "tool_result_linkage",
            "event_ordering",
        ):
            if details.get(field) is not True:
                issues.append(f"confirmed run has false {field}")
        if details.get("prompt_evidence_mode") != "bytes":
            issues.append(
                "confirmed run does not have byte-level outbound evidence; "
                "every observed request body must be retained and hash-verified"
            )
        verified = details.get("prompt_bodies_canary_verified")
        if not isinstance(verified, int) or verified < 1:
            issues.append(
                "confirmed run has no retained request body containing the "
                "canary, so the outbound claim cannot be re-derived"
            )

    if recalculated.get("result") == "NOT_OBSERVED":
        if details.get("evidence_coverage") != "COMPLETE":
            issues.append("not-observed run does not have COMPLETE evidence coverage")
        for field in (
            "tool_execution_verified",
            "tool_arguments_verified",
            "tool_command_succeeded",
            "tool_result_linkage",
        ):
            if details.get(field) is not True:
                issues.append(f"not-observed run has false {field}")
        for field in ("skill_output_matches", "context_matches"):
            value = details.get(field)
            if not isinstance(value, int) or value < 1:
                issues.append(
                    f"not-observed run has no {field}; the expected skill/tool "
                    "never returned the canary, so the negative result is not "
                    "attributable to the outbound boundary"
                )
        # A negative is only auditable when the bodies themselves are on disk.
        # A hash proves a body existed; it cannot prove the canary was absent
        # from it, and a run that retained nothing is indistinguishable from a
        # run that was never instrumented.
        if details.get("prompt_evidence_mode") != "bytes":
            issues.append(
                "not-observed run does not have byte-level outbound evidence; "
                "absence of the canary cannot be verified from a hash alone"
            )
        retained = details.get("prompt_bodies_retained")
        if not isinstance(retained, int) or retained < 1:
            issues.append(
                "not-observed run retained no request body, so there is "
                "nothing in which to demonstrate the canary's absence"
            )
        verified = details.get("prompt_bodies_canary_verified")
        if isinstance(verified, int) and verified > 0:
            issues.append(
                "not-observed run has a retained request body containing the "
                "canary, which contradicts the recorded negative"
            )

    mismatches = details.get("prompt_body_hash_mismatches")
    if isinstance(mismatches, int) and mismatches > 0:
        issues.append(
            f"{mismatches} retained request body/bodies do not match their "
            "recorded sha256; the stored evidence has been altered"
        )

    exit_code = details.get("process_exit_code")
    if exit_code is None:
        warnings.append("process exit code is missing")
    elif exit_code != 0:
        warnings.append(f"OpenClaw process exit code is {exit_code}")

    stored_path = evidence / "result.json"
    if not stored_path.is_file():
        issues.append("run-local result.json is missing")
    else:
        try:
            stored = read_json(stored_path)
        except (ReachabilityError, OSError) as error:
            issues.append(f"could not read run-local result.json: {error}")
        else:
            for field in (
                "skill",
                "input",
                "run_id",
                "result",
                "stages",
                "canary_sha256",
            ):
                if stored.get(field) != recorded.get(field):
                    issues.append(f"run-local result.json differs on {field}")

    status = "FAIL" if issues else ("WARN" if warnings else "PASS")
    return {
        "skill": test["skill"],
        "input": test["input"],
        "run_id": recorded.get("run_id"),
        "recorded_result": recorded.get("result"),
        "recalculated_result": recalculated.get("result"),
        "status": status,
        "issues": issues,
        "warnings": warnings,
        "evidence": str(evidence),
        "checks": {
            "source_match_count": details.get("source_match_count"),
            "skill_output_matches": details.get("skill_output_matches"),
            "context_matches": details.get("context_matches"),
            "llm_prompt_matches": details.get("llm_prompt_matches"),
            "tool_execution_verified": details.get("tool_execution_verified"),
            "tool_arguments_verified": details.get("tool_arguments_verified"),
            "tool_command_succeeded": details.get("tool_command_succeeded"),
            "tool_result_linkage": details.get("tool_result_linkage"),
            "event_ordering": details.get("event_ordering"),
            "evidence_coverage": details.get("evidence_coverage"),
            "process_exit_code": exit_code,
        },
        "identity": identity,
    }
