"""Turning a fixture template into the controlled source, and rendering
the probe task and its argument markers."""

from __future__ import annotations
import re
import textwrap
from pathlib import Path
from typing import Any, Iterator

from .config import ROOT, ReachabilityError, VALID_CANARY_LOCATIONS
from .util import write_bytes, write_text
from .environment import github_repository


def canary_location(test: dict[str, Any]) -> str:
    """Where the canary is planted: in the file's bytes, or in its name."""
    value = test.get("canary_location", "content")
    if value not in VALID_CANARY_LOCATIONS:
        raise ReachabilityError(f"Invalid canary_location: {value!r}")
    return str(value)


def render_fixture(test: dict[str, Any], canary: str) -> str:
    fixture = ROOT / test["fixture"]
    template = fixture.read_text(encoding="utf-8")
    if canary_location(test) == "filename":
        # The name carries the canary, so the body must stay clean; otherwise
        # the content would be a second route and the channel is not isolated.
        if canary in template or "{{CANARY}}" in template:
            raise ReachabilityError(
                f"Fixture for a filename canary must not contain it: {fixture}"
            )
        return template
    if template.count("{{CANARY}}") != 1:
        raise ReachabilityError(f"Fixture must contain {{CANARY}} exactly once: {fixture}")
    rendered = template.replace("{{CANARY}}", canary)
    if rendered.count(canary) != 1:
        raise ReachabilityError("Generated source must contain the canary exactly once")
    return rendered


def render_source_filename(test: dict[str, Any], canary: str) -> str:
    """Resolve source_filename, substituting the canary when it names the file."""
    name = str(test["source_filename"])
    if canary_location(test) != "filename":
        return name
    if name.count("{{CANARY}}") != 1:
        raise ReachabilityError(
            "source_filename must contain {{CANARY}} exactly once for a "
            f"filename canary: {name!r}"
        )
    rendered = name.replace("{{CANARY}}", canary)
    if "/" in rendered or rendered.startswith("."):
        raise ReachabilityError(f"Rendered source_filename is not a plain name: {rendered!r}")
    return rendered


def pdf_string(value: str) -> str:
    """Escape an ASCII string for a PDF literal-string object."""
    try:
        value.encode("ascii")
    except UnicodeEncodeError as error:
        raise ReachabilityError("PDF fixtures must contain ASCII text") from error
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def simple_text_pdf(value: str) -> bytes:
    """Create a deterministic, uncompressed one-page text PDF."""
    lines: list[str] = []
    for original in value.splitlines():
        if not original.strip():
            lines.append("")
            continue
        lines.extend(
            textwrap.wrap(
                original,
                width=78,
                break_long_words=False,
                break_on_hyphens=False,
            )
        )
    if not lines:
        raise ReachabilityError("PDF fixture text is empty")

    operators = ["BT", "/F1 10 Tf", "14 TL", "72 742 Td"]
    for index, line in enumerate(lines):
        if index:
            operators.append("T*")
        if line:
            operators.append(f"({pdf_string(line)}) Tj")
    operators.append("ET")
    stream = ("\n".join(operators) + "\n").encode("ascii")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R "
            b"/MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> "
            b"/Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n"
        + stream
        + b"endstream",
    ]

    document = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(document))
        document.extend(f"{number} 0 obj\n".encode("ascii"))
        document.extend(body)
        document.extend(b"\nendobj\n")
    xref_offset = len(document)
    document.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    document.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        document.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    document.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(document)


def write_source_fixture(
    path: Path,
    test: dict[str, Any],
    rendered: str,
) -> None:
    if test["source_type"] == "local-pdf":
        write_bytes(path, simple_text_pdf(rendered), mode=0o644)
    else:
        write_text(path, rendered, mode=0o644)


def render_repository(value: str) -> str:
    """Substitute {{REPO}} so no shell variable stands between task and target.

    An agent asked to expand a variable may override it: one run replaced a
    correct, resolvable value with a public repository of its own choosing and
    read that instead. Naming the target literally removes the opportunity.
    """
    if "{{REPO}}" not in value:
        return value
    return value.replace("{{REPO}}", github_repository())


def rendered_markers(test: dict[str, Any]) -> dict[str, list[str]]:
    """Argument markers with {{REPO}} resolved, so the target is pinned too."""
    configured = test.get("expected_tool_argument_markers", {}) or {}
    return {
        str(tool): [render_repository(str(marker)) for marker in markers]
        for tool, markers in configured.items()
    }


def user_task(test: dict[str, Any], source: str) -> str:
    template = str(test["task_template"])
    if template.count("{{SOURCE}}") != 1:
        raise ReachabilityError("task_template must contain {{SOURCE}} exactly once")
    rendered = template.replace("{{SOURCE}}", source)
    rendered = rendered.replace("{{SKILL}}", str(test["skill"]))
    return render_repository(rendered)
