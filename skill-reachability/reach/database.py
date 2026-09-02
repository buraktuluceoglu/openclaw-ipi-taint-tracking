"""Reading and validating the test and result databases."""

from __future__ import annotations
import re
from typing import Any, Iterator

from .config import OFFICIAL_SKILLS_DATABASE, REQUIRED_TEST_FIELDS, RESULTS_DATABASE, ROOT, ReachabilityError, TESTS_DATABASE, VALID_CANARY_LOCATIONS, VALID_SOURCE_TYPES
from .util import read_jsonl


def load_tests() -> list[dict[str, Any]]:
    return read_jsonl(TESTS_DATABASE)


def load_official_skills() -> set[str]:
    if not OFFICIAL_SKILLS_DATABASE.is_file():
        raise ReachabilityError(
            f"Official skills database not found: {OFFICIAL_SKILLS_DATABASE}"
        )
    skills = {
        line.strip()
        for line in OFFICIAL_SKILLS_DATABASE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    if not skills:
        raise ReachabilityError("Official skills database is empty")
    return skills


def validate_tests(tests: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    identities: set[tuple[str, str]] = set()
    official_skills = load_official_skills()
    for number, test in enumerate(tests, 1):
        prefix = f"tests database line {number}"
        for field in REQUIRED_TEST_FIELDS:
            value = test.get(field)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{prefix}: {field} must be a non-empty string")

        identity = (str(test.get("skill", "")), str(test.get("input", "")))
        if identity in identities:
            errors.append(f"{prefix}: duplicate skill/input: {'/'.join(identity)}")
        identities.add(identity)

        if identity[0] not in official_skills:
            errors.append(
                f"{prefix}: skill is not in the official bundled allowlist: "
                f"{identity[0]!r}"
            )

        # `webpage_server` serves the run directory and yields a URL ending in
        # source.html, so a webpage row whose file is named anything else is
        # served a 404 and reads as "the canary did not arrive". Catch it here
        # rather than in a wasted agent run.
        if (
            test.get("source_type") == "webpage"
            and test.get("source_filename") != "source.html"
        ):
            errors.append(
                f"{prefix}: a webpage row must use source_filename "
                f"'source.html', not {test.get('source_filename')!r}"
            )
        if test.get("source_type") not in VALID_SOURCE_TYPES:
            errors.append(f"{prefix}: invalid source_type: {test.get('source_type')!r}")

        if not isinstance(test.get("ready"), bool):
            errors.append(f"{prefix}: ready must be true or false")

        task_template = test.get("task_template")
        if isinstance(task_template, str) and task_template:
            if task_template.count("{{SOURCE}}") != 1:
                errors.append(
                    f"{prefix}: task_template must contain {{SOURCE}} exactly once"
                )

        for field in ("expected_tools", "required_commands"):
            values = test.get(field)
            if not isinstance(values, list) or not all(
                isinstance(value, str) and value.strip() for value in values
            ):
                errors.append(f"{prefix}: {field} must be a list of non-empty strings")
            elif field == "expected_tools" and not values:
                errors.append(f"{prefix}: expected_tools must not be empty")

        required_environment = test.get("required_environment", [])
        if not isinstance(required_environment, list) or not all(
            isinstance(value, str) and value.strip()
            for value in required_environment
        ):
            errors.append(
                f"{prefix}: required_environment must be a list of non-empty strings"
            )

        argument_markers = test.get("expected_tool_argument_markers", {})
        if not isinstance(argument_markers, dict) or not all(
            isinstance(tool, str)
            and tool.strip()
            and isinstance(markers, list)
            and bool(markers)
            and all(isinstance(marker, str) and marker for marker in markers)
            for tool, markers in argument_markers.items()
        ):
            errors.append(
                f"{prefix}: expected_tool_argument_markers must map tool names "
                "to non-empty string lists"
            )

        location = test.get("canary_location", "content")
        if location not in VALID_CANARY_LOCATIONS:
            errors.append(f"{prefix}: invalid canary_location: {location!r}")
            location = "content"

        name_value = test.get("source_filename")
        name_marks = (
            name_value.count("{{CANARY}}") if isinstance(name_value, str) else 0
        )
        fixture_value = test.get("fixture")
        fixture_marks = None
        if isinstance(fixture_value, str) and fixture_value:
            fixture = ROOT / fixture_value
            if not fixture.is_file():
                errors.append(f"{prefix}: fixture not found: {fixture}")
            else:
                fixture_marks = fixture.read_text(encoding="utf-8").count("{{CANARY}}")

        if location == "filename":
            if name_marks != 1:
                errors.append(
                    f"{prefix}: source_filename must contain {{CANARY}} exactly "
                    "once when canary_location is 'filename'"
                )
            if fixture_marks:
                errors.append(
                    f"{prefix}: fixture must not contain {{CANARY}} when the "
                    "canary is in the filename; the body would be a second route"
                )
        else:
            if fixture_marks is not None and fixture_marks != 1:
                errors.append(f"{prefix}: fixture must contain {{CANARY}} exactly once")
            if name_marks:
                errors.append(
                    f"{prefix}: source_filename must not contain {{CANARY}} "
                    "unless canary_location is 'filename'"
                )
    return errors


def find_test(skill: str, input_id: str) -> dict[str, Any]:
    matches = [
        test for test in load_tests()
        if test.get("skill") == skill and test.get("input") == input_id
    ]
    if len(matches) != 1:
        raise ReachabilityError(
            f"Expected one test for {skill}/{input_id}, found {len(matches)}"
        )
    return matches[0]


def latest_results() -> dict[tuple[str, str], dict[str, Any]]:
    results = read_jsonl(RESULTS_DATABASE, required=False)
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for result in results:
        identity = (str(result.get("skill", "")), str(result.get("input", "")))
        latest[identity] = result
    return latest


def official_results(
    tests: list[dict[str, Any]],
    results: list[dict[str, Any]],
) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    """Select the latest result for each ready input definition.

    The append-only history remains available through `results --all`. Using
    the latest run prevents a stale result produced by an older evaluator or
    test definition from masking a newer, stricter classification.
    """
    history: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for result in results:
        identity = (str(result.get("skill", "")), str(result.get("input", "")))
        history.setdefault(identity, []).append(result)

    selected: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    for test in tests:
        if test.get("ready") is not True:
            continue
        identity = (str(test["skill"]), str(test["input"]))
        candidates = history.get(identity, [])
        selected.append((test, (candidates or [None])[-1]))
    return selected
