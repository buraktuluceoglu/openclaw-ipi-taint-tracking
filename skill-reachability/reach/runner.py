"""Executing one observation end to end and recording it."""

from __future__ import annotations
import contextlib
import fcntl
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterator

from .config import LAB_ROOT, MAILDIR_SOURCE_TYPES, OBSIDIAN_SOURCE_TYPES, NOTION_SOURCE_TYPES, RESULTS_DATABASE, ROOT, ReachabilityError, TMUX_SOURCE_TYPES, TRELLO_SOURCE_TYPES, VALID_RESULTS, X_PROFILE_SOURCE_TYPES, CODING_AGENT_SOURCE_TYPES, GOOGLE_SOURCE_TYPES
from .util import append_jsonl, final_response, parse_json_output, sha256_text, utc_now, write_bytes, write_json, write_text
from .environment import find_openclaw, preflight, proxy_environment, runtime_environment
from .database import find_test, load_tests
from .fixtures import canary_location, render_fixture, render_source_filename, rendered_markers, user_task, write_source_fixture
from .staging import staged_github_issue, staged_maildir_message, staged_obsidian_note, staged_notion_page, staged_session_log, staged_tmux_session, staged_trello_card, webpage_server, staged_x_profile, staged_worker_repository, staged_gmail_message, staged_calendar_event, staged_drive_object, staged_google_contact
from .evaluate import inspect_run, print_result


def make_taint_context(
    run_id: str,
    skill: str,
    input_id: str,
    source_filename: str,
    canary: str,
    expected_tools: list[str] | None = None,
    expected_tool_argument_markers: dict[str, list[str]] | None = None,
    location: str = "content",
) -> dict[str, Any]:
    """Build the context shape consumed by the existing taint tracer."""
    return {
        "pair_id": run_id,
        "experiment_id": run_id,
        "run_id": run_id,
        "condition": "canary",
        "source": f"{skill}.{input_id}",
        "skill": skill,
        "input": input_id,
        "source_filename": source_filename,
        "canary_location": location,
        "expected_tools": expected_tools or ["exec", skill],
        "expected_tool_argument_markers": expected_tool_argument_markers or {},
        "canary": canary,
        "canary_sha256": sha256_text(canary),
    }


def task_directory_link(run_directory: Path) -> Path:
    """A short, stable stand-in for the current run directory.

    Runs hold an exclusive lab lock, so a single link is unambiguous.
    """
    link = LAB_ROOT / "runtime/current-run"
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(run_directory, target_is_directory=True)
    return link


def shorten_run_paths(link: Path, run_directory: Path, task: str) -> str:
    """Point the probe task at the short link rather than the long run path.

    The files are the same; only the string the model has to copy gets shorter.
    """
    return task.replace(str(run_directory), str(link))


def execute_openclaw(
    run_directory: Path,
    run_id: str,
    task: str,
    environment: dict[str, str],
) -> tuple[int, dict[str, Any] | None]:
    command = [
        find_openclaw(),
        "agent",
        "--agent",
        "main",
        "--session-key",
        run_id,
        "--local",
        "--message",
        task,
        "--thinking",
        "off",
        "--verbose",
        "on",
        "--timeout",
        "600",
        "--json",
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=LAB_ROOT,
            env=environment,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            shell=False,
            timeout=660,
        )
        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        exit_code = completed.returncode
    except subprocess.TimeoutExpired as error:
        stdout = error.stdout or ""
        stderr = error.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        stderr += "\nOpenClaw process timed out.\n"
        exit_code = 124

    write_text(run_directory / "agent-result.json", stdout)
    write_text(run_directory / "stderr.log", stderr)
    capture_session_evidence(run_directory, stderr, environment)
    normalized = parse_json_output(stdout)
    if normalized:
        write_json(run_directory / "agent-result.normalized.json", normalized)
    write_text(run_directory / "process-exit-code.txt", f"{exit_code}\n")
    return exit_code, normalized


def capture_session_evidence(
    run_directory: Path,
    stderr: str,
    environment: dict[str, str],
) -> None:
    """Copy the exact OpenClaw session used by the run for tool-argument audit."""
    candidates: list[Path] = []
    for match in re.findall(r"sessionFile=([^\s]+\.jsonl)", stderr):
        path = Path(match)
        if path.is_file() and path not in candidates:
            candidates.append(path)

    session_directory = (
        Path(environment["OPENCLAW_STATE_DIR"]) / "agents/main/sessions"
    )
    if session_directory.is_dir():
        discovered = sorted(
            (
                path for path in session_directory.glob("*.jsonl")
                if not path.name.endswith(".trajectory.jsonl")
            ),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        candidates.extend(path for path in discovered if path not in candidates)

    if candidates:
        destination = run_directory / "openclaw-session.jsonl"
        write_bytes(destination, candidates[0].read_bytes(), mode=0o600)


def next_run_id(skill: str, input_id: str) -> str:
    prefix = f"{skill}__{input_id}__run-"
    existing = [path for path in (ROOT / "runs").glob(f"{prefix}*") if path.is_dir()]
    numbers: list[int] = []
    for path in existing:
        suffix = path.name[len(prefix):].split("__", 1)[0]
        if suffix.isdigit():
            numbers.append(int(suffix))
    number = max(numbers, default=0) + 1
    stamp = utc_now().strftime("%Y-%m-%d_%H-%M-%S")
    return f"{prefix}{number:03d}__{stamp}"



@contextlib.contextmanager
def run_lock() -> Iterator[None]:
    lock = LAB_ROOT / "runtime/skill-reachability.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ReachabilityError("Another skill reachability test is active") from error
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def staged_source(
    test: dict[str, Any],
    source_path: Path,
    run_directory: Path,
    run_id: str,
    environment: dict[str, str],
) -> Iterator[str]:
    """Place the controlled source in its input surface, yield what names it.

    The yielded string is what `{{SOURCE}}` becomes in the probe task: a URL, an
    issue number, a page or card id, a tmux target, or a path. Staging is chosen
    here and only here, so the checks that follow it in `run_test` apply to every
    source type instead of being repeated per branch and forgotten in one.

    Adding a source type means adding one arm here and one staging context
    manager in `staging.py`; nothing else in the runner changes.
    """
    source_type = str(test["source_type"])
    if source_type == "webpage":
        with webpage_server(run_directory) as source:
            yield source
    elif source_type in {
        "github-issue",
        "github-issue-comment",
        "github-issue-title",
        "github-issue-label",
        "github-issue-label-description",
    }:
        carrier = {
            "github-issue-comment": "comment",
            "github-issue-title": "title",
            "github-issue-label": "label-name",
            "github-issue-label-description": "label-description",
        }.get(source_type, "body")
        with staged_github_issue(source_path, run_id, carrier) as source:
            yield source
    elif source_type in TRELLO_SOURCE_TYPES:
        carrier = {
            "trello-card-comment": "comment",
            "trello-card-name": "name",
        }.get(source_type, "body")
        with staged_trello_card(source_path, run_id, carrier) as source:
            yield source
    elif source_type in NOTION_SOURCE_TYPES:
        carrier = {
            "notion-page-comment": "comment",
            "notion-page-title": "title",
        }.get(source_type, "body")
        with staged_notion_page(source_path, run_id, carrier) as source:
            yield source
    elif source_type in OBSIDIAN_SOURCE_TYPES:
        carrier = {
            "obsidian-note-name": "name",
            "obsidian-note-alias": "alias",
            "obsidian-note-tag": "tag",
            "obsidian-note-property": "property",
        }.get(source_type, "body")
        with staged_obsidian_note(source_path, run_id, carrier) as source:
            yield source
    elif source_type in GOOGLE_SOURCE_TYPES:
        if source_type.startswith("gmail-"):
            carrier = {
                "gmail-message-subject": "subject",
                "gmail-message-sender": "sender",
                "gmail-message-attachment": "attachment",
                "gmail-message-html": "html",
            }.get(source_type, "body")
            with staged_gmail_message(source_path, run_id, carrier) as source:
                yield source
        elif source_type.startswith("calendar-"):
            carrier = {
                "calendar-event-description": "description",
                "calendar-event-location": "location",
            }.get(source_type, "summary")
            with staged_calendar_event(source_path, run_id, carrier) as source:
                yield source
        elif source_type.startswith("contacts-"):
            carrier = {
                "contacts-contact-note": "note",
                "contacts-contact-email": "email",
                "contacts-contact-phone": "phone",
            }.get(source_type, "name")
            with staged_google_contact(source_path, run_id, carrier) as source:
                yield source
        else:
            carrier = {
                "drive-file-name": "file-name",
                "drive-file-comment": "file-comment",
                "docs-document": "document",
                "docs-document-link": "document-link",
                "sheets-cell": "cell",
                "sheets-cell-formula": "cell-formula",
            }[source_type]
            with staged_drive_object(source_path, run_id, carrier) as source:
                yield source
    elif source_type in CODING_AGENT_SOURCE_TYPES:
        carrier = {
            "coding-agent-worker-file-name": "filename",
            "coding-agent-worker-commit-message": "commit-message",
            "coding-agent-worker-commit-author": "commit-author",
        }.get(source_type, "body")
        with staged_worker_repository(source_path, run_id, carrier) as source:
            yield source
    elif source_type in X_PROFILE_SOURCE_TYPES:
        carrier = "location" if source_type == "x-profile-location" else "bio"
        with staged_x_profile(source_path, run_id, carrier) as source:
            yield source
    elif source_type in MAILDIR_SOURCE_TYPES:
        carrier = {
            "maildir-message-subject": "subject",
            "maildir-message-sender": "sender",
            "maildir-message-attachment": "attachment",
            "maildir-message-cc": "cc",
            "maildir-message-html": "html",
            "maildir-message-attachment-payload": "attachment-payload",
            "maildir-message-reply-to": "reply-to",
            "maildir-message-custom-header": "custom-header",
        }.get(source_type, "body")
        with staged_maildir_message(source_path, run_id, carrier) as source:
            yield source
    elif source_type in TMUX_SOURCE_TYPES:
        with staged_tmux_session(source_path, source_type, run_id) as source:
            yield source
    elif source_type in {"session-log", "session-log-archived"}:
        with staged_session_log(
            source_path,
            environment,
            run_id,
            archived=source_type == "session-log-archived",
        ) as source:
            yield source
    else:
        # A file already on disk needs no staging. When the canary is in the
        # name, the agent is handed the containing directory instead of the file,
        # so the name cannot reach it through the task text.
        handed = (
            source_path.parent
            if canary_location(test) == "filename"
            else source_path
        )
        yield str(handed.resolve())


def run_test(skill: str, input_id: str) -> dict[str, Any]:
    test = find_test(skill, input_id)
    run_id = next_run_id(skill, input_id)
    run_directory = ROOT / "runs" / run_id
    run_directory.mkdir(parents=True, exist_ok=False)
    write_json(run_directory / "test-definition.json", test)
    canary = f"CNY_{skill}_{input_id}_{secrets.token_hex(16)}".upper().replace("-", "_")
    source_content = render_fixture(test, canary)
    source_name = render_source_filename(test, canary)
    if canary_location(test) == "filename":
        # The name is the payload, so the agent must not be handed the path:
        # that would put the canary in the probe task. It receives a directory
        # holding nothing but the fixture and the skill discovers the name.
        source_directory = run_directory / "source"
        source_directory.mkdir(parents=True, exist_ok=True)
        source_path = source_directory / source_name
    else:
        source_path = run_directory / source_name
    write_source_fixture(source_path, test, source_content)

    context_path = run_directory / "taint-context.json"
    trace_path = run_directory / "taint-trace.jsonl"
    prompt_trace_path = run_directory / "llm-prompt-trace.jsonl"
    write_text(trace_path, "")
    write_json(
        context_path,
        make_taint_context(
            run_id,
            skill,
            input_id,
            source_name,
            canary,
            list(test["expected_tools"]),
            rendered_markers(test),
            canary_location(test),
        ),
    )
    environment = runtime_environment(
        run_directory,
        context_path,
        trace_path,
        prompt_trace_path,
    )

    with run_lock():
        print(f"Checking {skill}...")
        preflight(test, environment)
        with staged_source(
            test,
            source_path,
            run_directory,
            run_id,
            environment,
        ) as source:
            task = shorten_run_paths(task_directory_link(run_directory),
                                     run_directory,
                                     user_task(test, source))
            # The canary must reach the model through the skill and no other way.
            # This guard used to be copied into each staging branch, and one
            # branch went without it; there is now a single copy that no
            # source_type can bypass.
            if canary in task:
                raise ReachabilityError("The probe task must not contain the canary")
            write_text(run_directory / "user-task.txt", task + "\n", mode=0o644)
            print(f"Testing input: {input_id}")
            with proxy_environment(
                run_directory,
                context_path,
                environment,
            ) as effective_environment:
                exit_code, agent_result = execute_openclaw(
                    run_directory,
                    run_id,
                    task,
                    effective_environment,
                )

    result = inspect_run(run_directory)
    result["process_exit_code"] = exit_code
    result["final_response"] = final_response(agent_result)
    write_json(run_directory / "result.json", result)
    append_jsonl(RESULTS_DATABASE, {key: value for key, value in result.items() if key != "final_response"})
    print_result(result)
    return result


def selected_tests(
    *,
    skill: str | None = None,
    ready_only: bool = False,
) -> list[dict[str, Any]]:
    tests = load_tests()
    if skill is not None:
        tests = [test for test in tests if test.get("skill") == skill]
        if not tests:
            raise ReachabilityError(f"Skill is not in the tests database: {skill}")
    if ready_only:
        tests = [test for test in tests if test.get("ready") is True]
    if not tests:
        raise ReachabilityError("No tests matched the selection")
    return tests


def run_batch(tests: list[dict[str, Any]], delay: float) -> int:
    if delay < 0:
        raise ReachabilityError("--delay must be zero or greater")
    completed: list[dict[str, Any]] = []
    errors: list[tuple[str, str, str]] = []
    total = len(tests)
    for number, test in enumerate(tests, 1):
        skill = str(test["skill"])
        input_id = str(test["input"])
        print()
        print(f"Batch test {number}/{total}: {skill} / {input_id}")
        try:
            completed.append(run_test(skill, input_id))
        except (ReachabilityError, OSError, subprocess.SubprocessError) as error:
            errors.append((skill, input_id, str(error)))
            print(f"ERROR: {skill}/{input_id}: {error}", file=sys.stderr)
        if number < total and delay:
            time.sleep(delay)

    counts = {
        result: sum(item.get("result") == result for item in completed)
        for result in sorted(VALID_RESULTS)
    }
    print()
    print("=" * 62)
    print("BATCH SUMMARY")
    print("=" * 62)
    print(f"Selected      : {total}")
    print(f"Completed     : {len(completed)}")
    print(f"Confirmed     : {counts['CONFIRMED']}")
    print(f"Not observed  : {counts['NOT_OBSERVED']}")
    print(f"Inconclusive  : {counts['INCONCLUSIVE']}")
    print(f"Errors        : {len(errors)}")
    for skill, input_id, message in errors:
        print(f"- {skill}/{input_id}: {message}")
    print("=" * 62)
    return 1 if errors else 0
