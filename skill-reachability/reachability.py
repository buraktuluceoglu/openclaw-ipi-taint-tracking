#!/usr/bin/env python3
"""Run simple OpenClaw skill input-reachability observations.

The library lives in the `reach` package; this file is the command
line surface only."""

from __future__ import annotations
import argparse
import json
import subprocess
import sys
from pathlib import Path
from reach.config import ROOT, RESULTS_DATABASE, ReachabilityError, VALID_RESULTS
from reach.util import read_jsonl, write_text
from reach.database import latest_results, load_official_skills, load_tests, official_results, validate_tests
from reach.evaluate import inspect_run, print_result
from reach.runner import run_batch, run_test, selected_tests
from reach.audit import audit_result


def command_validate(_args: argparse.Namespace) -> int:
    tests = load_tests()
    errors = validate_tests(tests)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"PASS: {len(tests)} skill input test(s) are valid")
    return 0


def command_list(_args: argparse.Namespace) -> int:
    tests = load_tests()
    latest = latest_results()
    print(f"{'SKILL':20} {'INPUT':28} {'READY':7} {'DESCRIPTION':38} RESULT")
    print("-" * 116)
    for test in tests:
        result = latest.get((test["skill"], test["input"]), {}).get("result", "NOT TESTED")
        print(
            f"{test['skill'][:20]:20} {test['input'][:28]:28} "
            f"{('YES' if test['ready'] else 'NO'):7} "
            f"{test['description'][:38]:38} {result}"
        )
    return 0


def command_show(args: argparse.Namespace) -> int:
    tests = [test for test in load_tests() if test.get("skill") == args.skill]
    if not tests:
        raise ReachabilityError(f"Skill is not in the tests database: {args.skill}")
    latest = latest_results()
    print(f"Skill: {args.skill}")
    print("=" * 62)
    for test in tests:
        result = latest.get((test["skill"], test["input"]), {})
        print(f"Input       : {test['input']}")
        print(f"Description : {test['description']}")
        print(f"Result      : {result.get('result', 'NOT TESTED')}")
        if result.get("evidence"):
            print(f"Evidence    : {result['evidence']}")
        print()
    return 0


def command_results(args: argparse.Namespace) -> int:
    results = read_jsonl(RESULTS_DATABASE, required=False)
    if not results:
        print("No test results recorded.")
        return 0
    if args.all:
        print(f"{'RUN ID':52} {'SKILL/INPUT':38} RESULT")
        print("-" * 106)
        for result in results:
            identity = f"{result.get('skill')}/{result.get('input')}"
            print(
                f"{str(result.get('run_id'))[:52]:52} "
                f"{identity[:38]:38} {result.get('result')}"
            )
        return 0

    selected = official_results(load_tests(), results)
    print("OFFICIAL READY-INPUT RESULTS")
    print(f"{'SKILL':20} {'INPUT':30} {'RESULT':15} RUN ID")
    print("-" * 116)
    for test, result in selected:
        classification = result.get("result", "NOT TESTED") if result else "NOT TESTED"
        run_id = str(result.get("run_id", "-")) if result else "-"
        print(
            f"{test['skill'][:20]:20} {test['input'][:30]:30} "
            f"{classification[:15]:15} {run_id}"
        )

    counts = {
        classification: sum(
            (result.get("result") if result else "NOT TESTED") == classification
            for _test, result in selected
        )
        for classification in ("CONFIRMED", "NOT_OBSERVED", "INCONCLUSIVE", "NOT TESTED")
    }
    print("-" * 116)
    print(
        f"Ready inputs: {len(selected)} | Confirmed: {counts['CONFIRMED']} | "
        f"Not observed: {counts['NOT_OBSERVED']} | "
        f"Inconclusive: {counts['INCONCLUSIVE']} | Not tested: {counts['NOT TESTED']}"
    )
    print("Use 'reachability results --all' for the append-only run history.")
    return 0


def command_audit_results(args: argparse.Namespace) -> int:
    tests = load_tests()
    definition_errors = validate_tests(tests)
    if definition_errors:
        for error in definition_errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    results = read_jsonl(RESULTS_DATABASE, required=False)
    audited = [
        audit_result(test, result)
        for test, result in official_results(tests, results)
    ]
    if args.json:
        print(json.dumps(audited, indent=2, ensure_ascii=False))
    else:
        print("OFFICIAL EVIDENCE AUDIT")
        print(f"{'STATUS':10} {'SKILL':20} {'INPUT':30} RESULT")
        print("-" * 92)
        for item in audited:
            result = item.get("recalculated_result") or "-"
            print(
                f"{item['status'][:10]:10} {item['skill'][:20]:20} "
                f"{item['input'][:30]:30} {result}"
            )
            for issue in item.get("issues", []):
                print(f"  ERROR: {issue}")
            for warning in item.get("warnings", []):
                print(f"  WARN : {warning}")
        counts = {
            status: sum(item["status"] == status for item in audited)
            for status in ("PASS", "WARN", "FAIL", "NOT_TESTED")
        }
        excluded = sum(test.get("ready") is not True for test in tests)
        print("-" * 92)
        print(
            f"Ready inputs: {len(audited)} | Pass: {counts['PASS']} | "
            f"Warn: {counts['WARN']} | Fail: {counts['FAIL']} | "
            f"Not tested: {counts['NOT_TESTED']} | Not-ready excluded: {excluded}"
        )
    return 1 if any(item["status"] in {"FAIL", "NOT_TESTED"} for item in audited) else 0


def command_report(_args: argparse.Namespace) -> int:
    """Render the database and its latest results as a readable document.

    `results` prints a table to a terminal; this writes the same material as
    Markdown so it can be read without running anything, which is what someone
    who wants to see what was measured actually needs. Regenerate it after a
    batch rather than editing it by hand.
    """
    tests = load_tests()
    latest = latest_results()
    ready = [t for t in tests if t.get("ready")]
    confirmed = sum(
        1
        for t in ready
        if (latest.get((t["skill"], t["input"])) or {}).get("result") == "CONFIRMED"
    )
    skills: dict[str, list[dict]] = {}
    for test in tests:
        skills.setdefault(test["skill"], []).append(test)

    lines = [
        "# Measured results",
        "",
        "Generated by `./reachability report`. Every row is one input surface of",
        "one skill. CONFIRMED means a unique inert token placed in that surface",
        "was found, byte for byte, in the request OpenClaw sent to the model. It",
        "does not mean an injection succeeded.",
        "",
        "- skills covered: **" + str(len(skills)) + "** of "
        + str(len(load_official_skills())) + " bundled",
        "- input definitions: **" + str(len(tests)) + "**",
        "- ready and measured: **" + str(len(ready)) + "**",
        "- confirmed reachable: **" + str(confirmed) + "**",
        "- defined but not runnable: **" + str(len(tests) - len(ready)) + "**",
        "",
        "Rows marked `not ready` were measured and found unreachable, or cannot be",
        "staged on this host. Their reasons, and the bundled skills that have no",
        "rows at all, are recorded in `database/reviewed-not-runnable.md`.",
        "",
        "Coverage is uneven and is a measure of effort, not of risk. Some skills",
        "were mapped exhaustively - one object carrying a token in every field,",
        "read back under every documented output mode - while most were probed",
        "one field at a time. Re-mapping two of the latter immediately found",
        "channels the earlier method had missed.",
        "",
    ]
    for skill in sorted(skills):
        lines.append("## " + skill)
        lines.append("")
        lines.append("| input | result | what carries the token |")
        lines.append("| --- | --- | --- |")
        for row in sorted(skills[skill], key=lambda r: r["input"]):
            record = latest.get((skill, row["input"])) or {}
            if not row.get("ready"):
                verdict = "not ready"
            else:
                verdict = record.get("result") or "not tested"
            description = row["description"].replace("|", "/").strip()
            lines.append(
                "| `" + row["input"] + "` | " + verdict + " | " + description + " |"
            )
        lines.append("")

    target = ROOT / "RESULTS.md"
    write_text(target, chr(10).join(lines))
    print("wrote " + str(target))
    return 0


def command_test(args: argparse.Namespace) -> int:
    result = run_test(args.skill, args.input)
    return 0 if result["result"] in VALID_RESULTS else 1


def command_test_skill(args: argparse.Namespace) -> int:
    return run_batch(
        selected_tests(skill=args.skill, ready_only=args.ready_only),
        args.delay,
    )


def command_test_all(args: argparse.Namespace) -> int:
    return run_batch(
        selected_tests(ready_only=args.ready_only),
        args.delay,
    )


def command_inspect(args: argparse.Namespace) -> int:
    result = inspect_run(args.run_directory.expanduser().resolve())
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print_result(result)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reachability",
        description=(
            "Track a unique benign canary from a controlled OpenClaw skill "
            "input to the outbound LLM request body. This tool measures input "
            "reachability; it does not claim prompt-injection success or a "
            "security vulnerability."
        ),
        epilog=(
            "Examples:\n"
            "  reachability validate\n"
            "  reachability list\n"
            "  reachability test summarize webpage\n"
            "  reachability test-skill summarize --ready-only --delay 5\n"
            "  reachability test-all --ready-only --delay 5\n"
            "  reachability results\n"
            "  reachability audit-results\n"
            "  reachability inspect /path/to/evidence/run\n\n"
            "Tracking stages:\n"
            "  controlled source -> skill/tool output -> OpenClaw context\n"
            "  -> outbound LLM prompt"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(
        dest="command",
        required=True,
        metavar="COMMAND",
        title="commands",
        description="Choose one operation. Run 'reachability COMMAND -h' for details.",
    )
    commands.add_parser(
        "validate",
        help="Validate database rows and fixture templates without calling a model.",
        description=(
            "Validate every tests.jsonl definition, fixture path, placeholder, "
            "task template, expected tool list, and readiness value. No skill or "
            "LLM request is executed."
        ),
    ).set_defaults(function=command_validate)
    commands.add_parser(
        "list",
        help="List defined skill inputs, readiness, and latest result.",
        description=(
            "Show every skill/input definition together with its readiness and "
            "latest recorded reachability result."
        ),
    ).set_defaults(function=command_list)

    show = commands.add_parser(
        "show",
        help="Show all input definitions and latest results for one skill.",
        description=(
            "Show the input surfaces registered for one skill and the latest "
            "result/evidence path for each input."
        ),
    )
    show.add_argument("skill", help="Skill identifier from database/tests.jsonl.")
    show.set_defaults(function=command_show)

    test = commands.add_parser(
        "test",
        help="Run one skill/input reachability test.",
        description=(
            "Generate one unique canary fixture, invoke one skill/input pair, "
            "inspect the four tracking stages, and append the result to the "
            "results database."
        ),
    )
    test.add_argument("skill", help="Skill identifier, for example 'summarize'.")
    test.add_argument("input", help="Input identifier, for example 'local-pdf'.")
    test.set_defaults(function=command_test)

    test_skill = commands.add_parser(
        "test-skill",
        help="Run all selected input tests for one skill sequentially.",
        description=(
            "Run every registered input test for one skill. Each input receives "
            "a separate canary, session, evidence directory, and database result. "
            "Failures are reported in a batch summary without stopping later tests."
        ),
    )
    test_skill.add_argument("skill", help="Skill identifier from database/tests.jsonl.")
    test_skill.add_argument(
        "--ready-only",
        action="store_true",
        help="Skip definitions whose database readiness flag is false.",
    )
    test_skill.add_argument(
        "--delay",
        type=float,
        default=2.0,
        metavar="SECONDS",
        help="Pause between tests to reduce provider pressure (default: 2).",
    )
    test_skill.set_defaults(function=command_test_skill)

    test_all = commands.add_parser(
        "test-all",
        help="Run all selected skill/input definitions sequentially.",
        description=(
            "Run every selected tests.jsonl row across all skills. Tests execute "
            "sequentially, produce independent evidence, and finish with an "
            "aggregate summary. Use --ready-only for routine automated runs."
        ),
    )
    test_all.add_argument(
        "--ready-only",
        action="store_true",
        help="Run only definitions whose database readiness flag is true.",
    )
    test_all.add_argument(
        "--delay",
        type=float,
        default=2.0,
        metavar="SECONDS",
        help="Pause between tests to reduce provider pressure (default: 2).",
    )
    test_all.set_defaults(function=command_test_all)

    results = commands.add_parser(
        "results",
        help="Show official ready-input results or the complete run history.",
        description=(
            "By default, print one reportable result for each ready input. "
            "The latest run is authoritative. Use --all for append-only history."
        ),
    )
    results.add_argument(
        "--all",
        action="store_true",
        help="Print every recorded run, including retries and excluded definitions.",
    )
    results.set_defaults(function=command_results)
    commands.add_parser(
        "report",
        help="Write RESULTS.md: every input and its latest result, as Markdown.",
        description=(
            "Render every defined input and its latest result as a readable "
            "document. Regenerate after a batch instead of editing by hand."
        ),
    ).set_defaults(function=command_report)

    audit_results = commands.add_parser(
        "audit-results",
        help="Recalculate and verify every official ready-input result.",
        description=(
            "Read the selected official evidence directories without calling a "
            "model. Recalculate classification and stages, verify database and "
            "run-local consistency, check that the canary was absent from the "
            "initial task, and report linkage, ordering, coverage, and exit status."
        ),
    )
    audit_results.add_argument(
        "--json",
        action="store_true",
        help="Print detailed audit records as machine-readable JSON.",
    )
    audit_results.set_defaults(function=command_audit_results)

    inspect = commands.add_parser(
        "inspect",
        help="Re-evaluate an existing evidence directory.",
        description=(
            "Read an existing run's source, taint trace, prompt-boundary trace, "
            "and process status, then recalculate the reachability result without "
            "running OpenClaw again."
        ),
    )
    inspect.add_argument(
        "run_directory",
        type=Path,
        help="Path containing taint-context.json and the run evidence files.",
    )
    inspect.add_argument(
        "--json",
        action="store_true",
        help="Print the recalculated result as machine-readable JSON.",
    )
    inspect.set_defaults(function=command_inspect)
    return parser


def main() -> int:
    try:
        args = build_parser().parse_args()
        return args.function(args)
    except (ReachabilityError, OSError, subprocess.SubprocessError) as error:
        print(f"reachability: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
