"""Deriving the four reachability stages from the evidence on disk, and
explaining the first stage that failed."""

from __future__ import annotations
import hashlib
import json
from pathlib import Path
from typing import Any, Iterator

from .config import REDACTION_MASK, ReachabilityError
from .util import read_json, read_jsonl, sha256_text, source_occurrences, utc_now


def session_tool_calls(directory: Path) -> dict[str, dict[str, Any]]:
    """Return assistant tool calls keyed by their OpenClaw tool-call id."""
    calls: dict[str, dict[str, Any]] = {}
    for event in read_jsonl(directory / "openclaw-session.jsonl", required=False):
        message = event.get("message", event)
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for item in content:
            if not isinstance(item, dict) or item.get("type") != "toolCall":
                continue
            call_id = item.get("id") or item.get("toolCallId")
            if isinstance(call_id, str) and call_id:
                calls[call_id] = {
                    "tool": item.get("name"),
                    "arguments": item.get("arguments"),
                }
    return calls


def session_tool_results(directory: Path) -> dict[str, dict[str, Any]]:
    """Return persisted session tool results keyed by OpenClaw tool-call id."""
    results: dict[str, dict[str, Any]] = {}
    for event in read_jsonl(directory / "openclaw-session.jsonl", required=False):
        message = event.get("message", event)
        if not isinstance(message, dict) or message.get("role") != "toolResult":
            continue
        call_id = (
            message.get("toolCallId")
            or message.get("tool_call_id")
            or message.get("id")
        )
        if isinstance(call_id, str) and call_id:
            results[call_id] = {
                "tool": message.get("toolName") or message.get("name"),
                "is_error": (
                    message.get("isError")
                    if "isError" in message
                    else message.get("is_error")
                ),
            }
    return results


def evidence_events(path: Path) -> list[dict[str, Any]]:
    return read_jsonl(path, required=False)


def inspect_run(directory: Path) -> dict[str, Any]:
    context = read_json(directory / "taint-context.json")
    canary = context.get("canary")
    if not isinstance(canary, str) or not canary:
        raise ReachabilityError("taint-context.json does not contain a canary")
    canary_hash = sha256_text(canary)

    source_filename = context.get("source_filename")
    candidates = []
    if isinstance(source_filename, str) and source_filename:
        candidates.append(directory / source_filename)
        candidates.append(directory / "source" / source_filename)
    candidates.extend([directory / "source.html", directory / "source.txt"])
    source_path = next((path for path in candidates if path.is_file()), None)
    if source_path is None:
        raise ReachabilityError(f"Generated source was not found in: {directory}")
    location = context.get("canary_location", "content")
    if location == "filename":
        # The name is the controlled source. Counting the body would report zero
        # and read as a broken fixture rather than an isolated name channel.
        source_count = source_path.name.count(canary)
    else:
        source_count = source_occurrences(source_path, canary)

    trace = evidence_events(directory / "taint-trace.jsonl")
    # Stage-4 evidence comes from the proxy. Earlier runs wrote the same events
    # under two older filenames, so those directories stay readable.
    prompts = evidence_events(directory / "proxy-prompt-trace.jsonl")
    for older in ("relay-prompt-trace.jsonl", "llm-prompt-trace.jsonl"):
        if prompts:
            break
        prompts = evidence_events(directory / older)
    before_calls = [event for event in trace if event.get("hook") == "before_tool_call"]
    after_calls = [event for event in trace if event.get("hook") == "after_tool_call"]
    skill_name = str(context.get("skill", ""))
    configured_tools = context.get("expected_tools")
    expected_tool_names = (
        {
            str(tool)
            for tool in configured_tools
            if isinstance(tool, str) and tool
        }
        if isinstance(configured_tools, list)
        else {"exec", skill_name} - {""}
    )
    configured_markers = context.get("expected_tool_argument_markers", {})
    argument_markers = (
        configured_markers if isinstance(configured_markers, dict) else {}
    )
    recorded_calls = session_tool_calls(directory)
    recorded_results = session_tool_results(directory)

    # Markers that name a credential cannot be checked: OpenClaw writes the
    # session log with credential-shaped text replaced by a mask, and the log is
    # the only record of the arguments. Collect those so the diagnosis can say
    # the question was unanswerable rather than implying the agent went astray.
    markers_hidden_by_redaction: list[str] = []

    def arguments_match(tool_name: Any, call_id: Any) -> bool:
        markers = argument_markers.get(tool_name)
        if not markers:
            return True
        if not isinstance(call_id, str):
            return False
        call = recorded_calls.get(call_id)
        if not call or call.get("tool") != tool_name:
            return False
        serialized = json.dumps(
            call.get("arguments"),
            sort_keys=True,
            ensure_ascii=False,
        )
        missing = [marker for marker in markers if marker not in serialized]
        if missing and REDACTION_MASK in serialized:
            for marker in missing:
                if marker not in markers_hidden_by_redaction:
                    markers_hidden_by_redaction.append(marker)
        return not missing

    skill_output = [
        event for event in trace
        if event.get("hook") == "after_tool_call"
        and event.get("canary_present") is True
        and event.get("canary_sha256") == canary_hash
        and isinstance(event.get("details"), dict)
        and event["details"].get("tool_name") in expected_tool_names
        and arguments_match(
            event["details"].get("tool_name"),
            event["details"].get("tool_call_id"),
        )
    ]
    persisted = [
        event for event in trace
        if event.get("hook") == "tool_result_persist"
        and event.get("canary_present") is True
        and event.get("canary_sha256") == canary_hash
    ]
    observed_prompt_requests = [
        event for event in prompts
        if event.get("event") == "LLM_PROMPT_BOUNDARY"
        and event.get("request_body_observed") is True
        and event.get("canary_sha256") == canary_hash
    ]
    # The V2 prompt-boundary patch retains each observed request body next to
    # the trace. Where a body is present the canary decision is re-derived from
    # those bytes, so an outbound claim rests on stored evidence instead of a
    # boolean written by the observer. Records without a retained body fall back
    # to the recorded flag, which keeps runs from before V2 readable.
    prompt_body_state: dict[int, dict[str, Any]] = {}
    evidence_root = directory.resolve()
    for event in observed_prompt_requests:
        state: dict[str, Any] = {
            "retained": False,
            "hash_verified": False,
            "canary_in_bytes": None,
        }
        relative = event.get("request_body_path")
        if isinstance(relative, str) and relative:
            candidate = (directory / relative).resolve()
            if candidate.is_file() and evidence_root in candidate.parents:
                raw = candidate.read_bytes()
                recorded_hash = event.get("request_body_sha256")
                state["retained"] = True
                state["hash_verified"] = (
                    isinstance(recorded_hash, str)
                    and hashlib.sha256(raw).hexdigest() == recorded_hash
                )
                state["canary_in_bytes"] = canary.encode("utf-8") in raw
        prompt_body_state[id(event)] = state

    def prompt_carries_canary(event: dict[str, Any]) -> bool:
        state = prompt_body_state.get(id(event), {})
        if state.get("retained") and state.get("hash_verified"):
            return bool(state.get("canary_in_bytes"))
        return event.get("canary_present") is True

    raw_matching_prompts = [
        event for event in observed_prompt_requests
        if prompt_carries_canary(event)
    ]
    bodies_retained = sum(
        1 for state in prompt_body_state.values() if state["retained"]
    )
    bodies_hash_verified = sum(
        1 for state in prompt_body_state.values() if state["hash_verified"]
    )
    bodies_hash_mismatched = sum(
        1
        for state in prompt_body_state.values()
        if state["retained"] and not state["hash_verified"]
    )
    bodies_with_canary = sum(
        1
        for state in prompt_body_state.values()
        if state["hash_verified"] and state["canary_in_bytes"]
    )
    if observed_prompt_requests and bodies_hash_verified == len(
        observed_prompt_requests
    ):
        prompt_evidence_mode = "bytes"
    elif bodies_retained:
        prompt_evidence_mode = "mixed"
    else:
        prompt_evidence_mode = "flags"

    expected_before = [
        event for event in before_calls
        if isinstance(event.get("details"), dict)
        and event["details"].get("tool_name") in expected_tool_names
        and arguments_match(
            event["details"].get("tool_name"),
            event["details"].get("tool_call_id"),
        )
    ]
    expected_after = [
        event for event in after_calls
        if isinstance(event.get("details"), dict)
        and event["details"].get("tool_name") in expected_tool_names
        and event["details"].get("is_error") is not True
        and arguments_match(
            event["details"].get("tool_name"),
            event["details"].get("tool_call_id"),
        )
    ]
    expected_before_ids = {
        event["details"].get("tool_call_id") for event in expected_before
    } - {None}
    expected_after_ids = {
        event["details"].get("tool_call_id") for event in expected_after
    } - {None}
    trace_verified_ids = expected_before_ids & expected_after_ids
    tool_arguments_verified = (
        True
        if not argument_markers
        else any(
            arguments_match(call.get("tool"), call_id)
            for call_id, call in recorded_calls.items()
            if call.get("tool") in expected_tool_names
        )
    )
    successful_session_ids = {
        call_id
        for call_id, result_event in recorded_results.items()
        if result_event.get("is_error") is not True
    }
    tool_command_succeeded = (
        True
        if not argument_markers
        else bool(trace_verified_ids & successful_session_ids)
    )
    tool_execution_verified = bool(trace_verified_ids) and tool_command_succeeded

    output_ids = {
        event.get("details", {}).get("tool_call_id")
        for event in skill_output
        if isinstance(event.get("details"), dict)
    } - {None}
    persisted_ids = {
        event.get("details", {}).get("tool_call_id")
        for event in persisted
        if isinstance(event.get("details"), dict)
    } - {None}
    linkage = bool(output_ids & persisted_ids)
    linked_persisted = [
        event for event in persisted
        if isinstance(event.get("details"), dict)
        and event["details"].get("tool_call_id") in output_ids
    ]
    ordered_prompt_ids: set[int] = set()
    ordering = False
    for output in skill_output:
        output_id = output.get("details", {}).get("tool_call_id")
        output_time = output.get("observed_at")
        if not isinstance(output_time, str) or output_id is None:
            continue
        for context_event in linked_persisted:
            if context_event.get("details", {}).get("tool_call_id") != output_id:
                continue
            context_time = context_event.get("observed_at")
            if not isinstance(context_time, str) or output_time > context_time:
                continue
            for prompt in raw_matching_prompts:
                prompt_time = prompt.get("observed_at")
                if isinstance(prompt_time, str) and context_time <= prompt_time:
                    ordered_prompt_ids.add(id(prompt))
                    ordering = True
    matching_prompts = [
        prompt for prompt in raw_matching_prompts
        if id(prompt) in ordered_prompt_ids
    ]

    process_exit_path = directory / "process-exit-code.txt"
    process_exit_code: int | None = None
    if process_exit_path.is_file():
        try:
            process_exit_code = int(process_exit_path.read_text(encoding="utf-8").strip())
        except ValueError:
            process_exit_code = None

    instrumentation_observed = bool(trace) and bool(observed_prompt_requests)

    # A negative result may only be reported when the expected skill/tool
    # actually returned the exact canary and its linked result was persisted.
    # Without those two stages the run measures that a command executed, not
    # that the controlled source was processed, so it cannot support a claim
    # about the outbound boundary.
    reliable_negative = (
        source_count == 1
        and instrumentation_observed
        and bool(skill_output)
        and bool(linked_persisted)
        and tool_execution_verified
        and tool_arguments_verified
        and tool_command_succeeded
        and process_exit_code in {None, 0}
        and not raw_matching_prompts
    )

    if source_count == 1 and matching_prompts and ordering:
        result = "CONFIRMED"
    elif raw_matching_prompts:
        result = "INCONCLUSIVE"
    elif reliable_negative:
        result = "NOT_OBSERVED"
    else:
        result = "INCONCLUSIVE"

    stages = {
        "source": source_count == 1,
        "skill_output": bool(skill_output),
        "openclaw_context": bool(linked_persisted),
        "llm_prompt": bool(matching_prompts),
    }
    confirmed_coverage = (
        all(stages.values())
        and tool_execution_verified
        and tool_arguments_verified
        and tool_command_succeeded
        and linkage
        and ordering
    )
    evidence_coverage = (
        "COMPLETE" if confirmed_coverage or reliable_negative else "PARTIAL"
    )

    # Diagnostic-only observations. These never affect the classification; they
    # exist so a failed run can report why a stage was not observed instead of
    # requiring the evidence directory to be read by hand.
    expected_name_calls = [
        event for event in before_calls
        if isinstance(event.get("details"), dict)
        and event["details"].get("tool_name") in expected_tool_names
    ]
    expected_tool_errored = any(
        event["details"].get("is_error") is True
        for event in after_calls
        if isinstance(event.get("details"), dict)
        and event["details"].get("tool_name") in expected_tool_names
    )
    return {
        "skill": context.get("skill", "unknown"),
        "input": context.get("input", "unknown"),
        "run_id": context.get("run_id") or context.get("experiment_id") or context.get("pair_id"),
        "observed_at": utc_now().isoformat(),
        "canary_sha256": canary_hash,
        "stages": stages,
        "details": {
            "source_match_count": source_count,
            "skill_output_matches": len(skill_output),
            "context_matches": len(linked_persisted),
            "raw_context_matches": len(persisted),
            "llm_prompt_matches": len(matching_prompts),
            "raw_llm_prompt_matches": len(raw_matching_prompts),
            "prompt_requests_observed": len(observed_prompt_requests),
            "prompt_evidence_mode": prompt_evidence_mode,
            "prompt_bodies_retained": bodies_retained,
            "prompt_bodies_hash_verified": bodies_hash_verified,
            "prompt_body_hash_mismatches": bodies_hash_mismatched,
            "prompt_bodies_canary_verified": bodies_with_canary,
            "tool_result_linkage": linkage,
            "event_ordering": ordering,
            "instrumentation_observed": instrumentation_observed,
            "tool_execution_verified": tool_execution_verified,
            "tool_arguments_verified": tool_arguments_verified,
            "markers_hidden_by_redaction": markers_hidden_by_redaction,
            "tool_command_succeeded": tool_command_succeeded,
            "expected_tools": sorted(expected_tool_names),
            "expected_tool_argument_markers": argument_markers,
            "expected_tool_invoked": bool(expected_name_calls),
            "expected_tool_errored": expected_tool_errored,
            "tool_attempts": [
                event.get("details", {}).get("tool_name")
                for event in before_calls
                if isinstance(event.get("details"), dict)
            ],
            "evidence_coverage": evidence_coverage,
            "process_exit_code": process_exit_code,
        },
        "result": result,
        "evidence": str(directory.resolve()),
    }


def diagnosis(result: dict[str, Any]) -> list[str]:
    """Explain the first tracking stage that was not observed.

    This reads only fields the result already carries and never changes the
    classification. Results written before the diagnostic keys existed fall
    back to what can be derived from the stage counters.
    """
    stages = result.get("stages") or {}
    details = result.get("details") or {}
    expected = [name for name in (details.get("expected_tools") or []) if name]
    attempts = [name for name in (details.get("tool_attempts") or []) if name]
    observed: list[str] = []
    for name in attempts:
        if name not in observed:
            observed.append(name)
    markers = details.get("expected_tool_argument_markers") or {}
    invoked = details.get("expected_tool_invoked")
    if invoked is None:
        invoked = bool(set(observed) & set(expected))

    lines: list[str] = []

    exit_code = details.get("process_exit_code")
    if exit_code not in (None, 0):
        return [
            f"The agent run did not complete: OpenClaw exited with code {exit_code}.",
            "  likely cause : the run failed before or during the agent loop, so "
            "no stage below reflects the skill under test",
            "  suggested fix: read the last lines of stderr.log in the evidence "
            "directory; provider auth and harness errors surface there",
        ]

    def report(
        stage: int,
        headline: str,
        cause: str,
        fix: str,
        facts: tuple[tuple[str, str], ...] = (),
    ) -> None:
        lines.append(f"Stage [{stage}] failed: {headline}")
        for label, value in facts:
            lines.append(f"  {label:<14}: {value}")
        lines.append(f"  {'likely cause':<14}: {cause}")
        lines.append(f"  {'suggested fix':<14}: {fix}")

    tools = (
        ("expected tools", ", ".join(expected) or "(none declared)"),
        ("observed tools", ", ".join(observed) or "(none called)"),
    )

    if not stages.get("source"):
        report(
            1,
            "the canary was not found exactly once in the generated source",
            "the fixture was not rendered into the run directory as expected",
            "check the fixture template and source_filename, then re-run",
        )
    elif not stages.get("skill_output"):
        if not invoked:
            report(
                2,
                "none of the expected tools were invoked",
                "the agent took a different path than the task template requires",
                "pin the exact command in task_template, or add the tool the "
                "agent actually used to expected_tools",
                tools,
            )
        elif markers and not details.get("tool_arguments_verified", True):
            # OpenClaw redacts credential-shaped text when it writes the session
            # log, and the marker check can only read what the log recorded. A
            # marker naming a credential is therefore unverifiable in principle,
            # not merely unmatched: saying "unexpected arguments" would blame the
            # agent for the harness asking an unanswerable question.
            unverifiable = details.get("markers_hidden_by_redaction") or []
            if unverifiable:
                report(
                    2,
                    "the required markers cannot be observed: the recorded "
                    "command is redacted",
                    "OpenClaw masks credential-shaped text in the session log, "
                    "so a marker naming a credential can never match",
                    "drop the credential from expected_tool_argument_markers and "
                    "pin the verb and target instead",
                    tools
                    + (
                        (
                            "unverifiable marks",
                            json.dumps(unverifiable, ensure_ascii=False),
                        ),
                    ),
                )
            else:
                report(
                    2,
                    "the expected tool ran with unexpected arguments",
                    "the invoked command did not contain every required marker",
                    "relax expected_tool_argument_markers, or pin the command in "
                    "task_template",
                    tools
                    + (
                        (
                            "required marks",
                            json.dumps(markers, ensure_ascii=False),
                        ),
                    ),
                )
        elif details.get("expected_tool_errored") or not details.get(
            "tool_command_succeeded", True
        ):
            report(
                2,
                "the expected tool was invoked but failed",
                "the skill command returned an error",
                "read stderr.log in the evidence directory for the failure",
                tools
                + (("process exit", str(details.get("process_exit_code"))),),
            )
        elif details.get("raw_llm_prompt_matches", 0):
            report(
                2,
                "the expected tool did not return the canary, yet the canary "
                "still reached an outbound prompt",
                "the agent obtained the content through a path other than the "
                "measured tool call, so this run says nothing about the "
                "declared path",
                "forbid the alternative path in task_template (for example "
                "disallow read), then re-run",
                tools
                + (
                    (
                        "unordered hits",
                        str(details.get("raw_llm_prompt_matches", 0)),
                    ),
                ),
            )
        else:
            report(
                2,
                "the expected tool ran but its result did not carry the canary",
                "the tool either never read the source, or it transforms the "
                "content so a verbatim canary cannot survive it",
                "read the tool output in the evidence directory; if the path "
                "paraphrases content, measure it with an observable effect "
                "instead of a literal token",
                tools,
            )
    elif not stages.get("openclaw_context"):
        report(
            3,
            "the tool result carried the canary but was not persisted to context",
            "no tool_result_persist event was linked to the tool call that "
            "returned the canary",
            "check that the tracer plugin is loaded and recording "
            "tool_result_persist",
            (
                (
                    "raw persists",
                    str(details.get("raw_context_matches", 0)),
                ),
            ),
        )
    elif not stages.get("llm_prompt"):
        raw_prompts = details.get("raw_llm_prompt_matches", 0)
        if raw_prompts:
            report(
                4,
                "the canary reached an outbound prompt but not in causal order",
                "the canary entered the prompt through a path other than the "
                "measured tool result",
                "forbid the alternative path in task_template (for example "
                "disallow read), then re-run",
                (("unordered hits", str(raw_prompts)),),
            )
        elif not details.get("prompt_requests_observed", 0):
            report(
                4,
                "no outbound prompt request body was observed",
                "the prompt boundary is not instrumented, so this stage cannot "
                "be measured at all",
                "verify the prompt-boundary patch is active before re-running",
            )
        else:
            report(
                4,
                "the canary did not appear in any outbound prompt",
                "the content was held at the boundary, or the run ended before "
                "a further model call",
                "no action if the negative is reportable; otherwise re-run",
                (
                    (
                        "prompts seen",
                        str(details.get("prompt_requests_observed", 0)),
                    ),
                ),
            )

    if result.get("result") == "NOT_OBSERVED":
        lines.append(
            "This negative is reportable: the skill returned the canary and the "
            "linked result was persisted, so the boundary was actually measured."
        )
    elif result.get("result") == "INCONCLUSIVE" and not lines:
        lines.append(
            "No single stage explains this result; re-evaluate the evidence "
            "directory by hand."
        )
    return lines


def print_result(result: dict[str, Any]) -> None:
    stages = result["stages"]
    observed = lambda value: "OBSERVED" if value else "NOT OBSERVED"  # noqa: E731
    print("=" * 62)
    print(f"Skill input reachability: {result['skill']} / {result['input']}")
    print("=" * 62)
    print(f"[1] Controlled source   {observed(stages['source'])}")
    print(f"[2] Skill/tool output   {observed(stages['skill_output'])}")
    print(f"[3] OpenClaw context    {observed(stages['openclaw_context'])}")
    print(f"[4] Outbound LLM prompt {observed(stages['llm_prompt'])}")
    print()
    print(
        "Skill execution verified: "
        f"{'YES' if result['details']['tool_execution_verified'] else 'NO'}"
    )
    print(f"Evidence coverage       : {result['details']['evidence_coverage']}")
    print(f"Result                  : {result['result']}")
    print(f"Evidence                : {result['evidence']}")
    if result["result"] != "CONFIRMED":
        explanation = diagnosis(result)
        if explanation:
            print()
            print("Diagnosis")
            for line in explanation:
                print(f"  {line}")
    print("=" * 62)
