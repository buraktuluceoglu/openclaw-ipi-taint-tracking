#!/usr/bin/env python3
"""Install, verify, or remove the OpenClaw LLM prompt-boundary observation patch.

The patch records one LLM_PROMPT_BOUNDARY event per outbound model request and,
from V2 onwards, retains the verbatim request body inside the active run
directory so that a reachability claim can be re-derived from stored bytes
instead of trusting a boolean written by the observer.

The patched file lives inside the vendored OpenClaw installation, whose name is
content-hashed and therefore changes between releases. The file is located by
searching for a single anchor statement rather than by a recorded filename, so
the patch can be reinstalled after an OpenClaw upgrade.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

MARKER = "OPENCLAW_IPI_PROMPT_BOUNDARY_PATCH_V2"
LEGACY_MARKERS = ("OPENCLAW_IPI_PROMPT_BOUNDARY_PATCH_V1",)
ANCHOR = "const synthesizeJsonAsSse = await requestBodyHasStreamTrue(request, baseInit);"
DEFAULT_DIST_GLOB = "~/.openclaw/tools/node-*/lib/node_modules/openclaw/dist"

LAB_ROOT = Path(__file__).resolve().parent
METADATA_PATH = LAB_ROOT / "runtime/openclaw-prompt-patch.json"

PATCH_JS = """\t\t// OPENCLAW_IPI_PROMPT_BOUNDARY_PATCH_V2
\t\tasync function recordIpiPromptBoundary(params) {
\t\t\ttry {
\t\t\t\tconst fs = process.getBuiltinModule("fs");
\t\t\t\tconst path = process.getBuiltinModule("path");
\t\t\t\tconst crypto = process.getBuiltinModule("crypto");
\t\t\t\tconst rootValue = process.env.OPENCLAW_IPI_LAB_ROOT;
\t\t\t\tconst traceValue = process.env.LLM_PROMPT_TRACE_PATH;
\t\t\t\tconst contextValue = process.env.TAINT_CONTEXT_PATH;
\t\t\t\tif (!rootValue || !traceValue || !contextValue) return;
\t\t\t\tif (!path.isAbsolute(traceValue) || !path.isAbsolute(contextValue)) return;
\t\t\t\tconst root = path.resolve(rootValue);
\t\t\t\tconst tracePath = path.resolve(traceValue);
\t\t\t\tconst contextPath = path.resolve(contextValue);
\t\t\t\tconst isInside = (candidate) => candidate === root || candidate.startsWith(`${root}${path.sep}`);
\t\t\t\tif (!isInside(tracePath) || !isInside(contextPath)) return;
\t\t\t\tif (!fs.existsSync(contextPath)) return;
\t\t\t\tconst context = JSON.parse(fs.readFileSync(contextPath, "utf8"));
\t\t\t\tif (typeof context.canary !== "string" || context.canary.length === 0) return;
\t\t\t\tlet body = null;
\t\t\t\tif (params.request instanceof Request) {
\t\t\t\t\ttry {
\t\t\t\t\t\tbody = await params.request.clone().text();
\t\t\t\t\t} catch {}
\t\t\t\t}
\t\t\t\tif (body === null) {
\t\t\t\t\tconst candidate = params.baseInit?.body;
\t\t\t\t\tif (typeof candidate === "string") body = candidate;
\t\t\t\t\telse if (Buffer.isBuffer(candidate)) body = candidate.toString("utf8");
\t\t\t\t\telse if (candidate instanceof Uint8Array) body = Buffer.from(candidate).toString("utf8");
\t\t\t\t\telse if (candidate instanceof URLSearchParams) body = candidate.toString();
\t\t\t\t}
\t\t\t\tlet endpointPath = null;
\t\t\t\ttry {
\t\t\t\t\tendpointPath = new URL(params.rawUrl).pathname;
\t\t\t\t} catch {}
\t\t\t\tconst observed = typeof body === "string";
\t\t\t\t// V2: retain the verbatim body so the observation can be audited from
\t\t\t\t// stored bytes. Every observed body is written, not only the ones that
\t\t\t\t// contain the canary: a run that stores nothing is indistinguishable
\t\t\t\t// from a run that was never instrumented, which would make a negative
\t\t\t\t// result unverifiable.
\t\t\t\tlet bodyPath = null;
\t\t\t\tif (observed) {
\t\t\t\t\ttry {
\t\t\t\t\t\tconst runValue = process.env.SKILL_REACHABILITY_RUN_DIR;
\t\t\t\t\t\tif (runValue && path.isAbsolute(runValue)) {
\t\t\t\t\t\t\tconst runDir = path.resolve(runValue);
\t\t\t\t\t\t\tif (isInside(runDir) && fs.existsSync(runDir)) {
\t\t\t\t\t\t\t\tconst promptsDir = path.join(runDir, "prompts");
\t\t\t\t\t\t\t\tfs.mkdirSync(promptsDir, { recursive: true, mode: 0o700 });
\t\t\t\t\t\t\t\tconst stamp = new Date().toISOString().replace(/[:.]/g, "-");
\t\t\t\t\t\t\t\tconst unique = crypto.randomBytes(6).toString("hex");
\t\t\t\t\t\t\t\tconst name = `${stamp}-${unique}.request.json`;
\t\t\t\t\t\t\t\tfs.writeFileSync(path.join(promptsDir, name), body, { encoding: "utf8", mode: 0o600 });
\t\t\t\t\t\t\t\tbodyPath = path.posix.join("prompts", name);
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t} catch {}
\t\t\t\t}
\t\t\t\tconst event = {
\t\t\t\t\tschema_version: 2,
\t\t\t\t\tevent: "LLM_PROMPT_BOUNDARY",
\t\t\t\t\tobserved_at: new Date().toISOString(),
\t\t\t\t\texperiment_id: context.experiment_id ?? context.pair_id ?? null,
\t\t\t\t\tcondition: context.condition ?? null,
\t\t\t\t\tmodel: typeof params.model?.id === "string" ? params.model.id : null,
\t\t\t\t\tprovider: typeof params.model?.provider === "string" ? params.model.provider : null,
\t\t\t\t\tendpoint_path: endpointPath,
\t\t\t\t\trequest_body_observed: observed,
\t\t\t\t\tcanary_sha256: context.canary_sha256 ?? crypto.createHash("sha256").update(context.canary).digest("hex"),
\t\t\t\t\tcanary_present: observed ? body.includes(context.canary) : null,
\t\t\t\t\trequest_body_sha256: observed ? crypto.createHash("sha256").update(body).digest("hex") : null,
\t\t\t\t\trequest_body_bytes: observed ? Buffer.byteLength(body, "utf8") : null,
\t\t\t\t\trequest_body_path: bodyPath
\t\t\t\t};
\t\t\t\tfs.mkdirSync(path.dirname(tracePath), { recursive: true, mode: 0o700 });
\t\t\t\tfs.appendFileSync(tracePath, `${JSON.stringify(event)}\\n`, { encoding: "utf8", mode: 0o600 });
\t\t\t} catch {
\t\t\t\t// Observation failures must not affect model execution.
\t\t\t}
\t\t}
\t\tawait recordIpiPromptBoundary({ request, baseInit, model, rawUrl });
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


class PatchError(RuntimeError):
    """Raised when the patch cannot be installed, verified, or removed."""


def locate_transport(dist: Path) -> Path:
    """Return the single dist file that carries the anchor statement."""
    if not dist.is_dir():
        raise PatchError(f"OpenClaw dist directory not found: {dist}")
    matches: list[Path] = []
    for candidate in sorted(dist.glob("*.js")):
        try:
            text = candidate.read_text(encoding="utf8")
        except (OSError, UnicodeDecodeError):
            continue
        if ANCHOR in text:
            matches.append(candidate)
    if not matches:
        raise PatchError(
            "No dist file contains the transport anchor. OpenClaw may have "
            "changed; update ANCHOR in this script."
        )
    if len(matches) > 1:
        names = ", ".join(path.name for path in matches)
        raise PatchError(f"Transport anchor is ambiguous across: {names}")
    return matches[0]


def resolve_dist(argument: str | None) -> Path:
    if argument:
        return Path(argument).expanduser().resolve()
    candidates = sorted(glob.glob(os.path.expanduser(DEFAULT_DIST_GLOB)))
    if not candidates:
        raise PatchError(
            "Could not locate the OpenClaw dist directory. Pass --dist "
            "explicitly."
        )
    return Path(candidates[-1]).resolve()


def installed_marker(text: str) -> str | None:
    for marker in (MARKER, *LEGACY_MARKERS):
        if marker in text:
            return marker
    return None


def write_metadata(payload: dict[str, object]) -> None:
    METADATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    METADATA_PATH.write_text(
        json.dumps(payload, indent=2, sort_keys=False) + "\n",
        encoding="utf8",
    )


def read_metadata() -> dict[str, object]:
    if not METADATA_PATH.is_file():
        return {}
    try:
        return json.loads(METADATA_PATH.read_text(encoding="utf8"))
    except json.JSONDecodeError:
        return {}


def command_status(args: argparse.Namespace) -> int:
    dist = resolve_dist(args.dist)
    transport = locate_transport(dist)
    raw = transport.read_bytes()
    text = raw.decode("utf8")
    marker = installed_marker(text)
    metadata = read_metadata()
    live_sha = sha256_bytes(raw)

    print(f"dist            : {dist}")
    print(f"transport       : {transport.name}")
    print(f"patch installed : {marker or 'NO'}")
    print(f"live sha256     : {live_sha}")
    print(f"body retention  : {'YES' if 'request_body_path' in text else 'NO'}")

    recorded = metadata.get("patched_sha256")
    if not metadata:
        print("metadata        : absent")
        return 0 if marker == MARKER else 1
    print(f"metadata status : {metadata.get('status')}")
    print(f"metadata marker : {metadata.get('patch_marker')}")
    if recorded == live_sha:
        print("drift           : none (live file matches metadata)")
    else:
        print("drift           : MISMATCH — live file differs from metadata")
        return 1
    return 0 if marker == MARKER else 1


def command_install(args: argparse.Namespace) -> int:
    dist = resolve_dist(args.dist)
    transport = locate_transport(dist)
    raw = transport.read_bytes()
    text = raw.decode("utf8")

    existing = installed_marker(text)
    if existing == MARKER and not args.force:
        print(f"{MARKER} is already installed in {transport.name}")
        return 0
    if existing is not None:
        metadata = read_metadata()
        backup = metadata.get("backup_file")
        if not (isinstance(backup, str) and Path(backup).is_file()):
            raise PatchError(
                f"{existing} is installed but its backup is unavailable; "
                "restore the file from the OpenClaw package before patching."
            )
        print(f"removing {existing} by restoring {Path(backup).name}")
        shutil.copyfile(backup, transport)
        raw = transport.read_bytes()
        text = raw.decode("utf8")
        if installed_marker(text) is not None:
            raise PatchError("Restored file still contains a patch marker")

    if text.count(ANCHOR) != 1:
        raise PatchError(
            f"Anchor must appear exactly once, found {text.count(ANCHOR)}"
        )

    original_sha = sha256_bytes(raw)
    original_mode = transport.stat().st_mode & 0o7777
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = transport.with_name(f"{transport.name}.before-ipi-prompt-{stamp}")
    shutil.copyfile(transport, backup_path)

    patched = text.replace(ANCHOR, PATCH_JS + "\t\t" + ANCHOR, 1)
    transport.write_text(patched, encoding="utf8")
    os.chmod(transport, original_mode)
    patched_sha = sha256_bytes(transport.read_bytes())

    write_metadata(
        {
            "schema_version": 2,
            "status": "installed",
            "installed_at": utc_now(),
            "transport_file": str(transport),
            "backup_file": str(backup_path),
            "original_mode": original_mode,
            "original_sha256": original_sha,
            "patched_sha256": patched_sha,
            "patch_marker": MARKER,
            "anchor": ANCHOR,
        }
    )
    print(f"installed {MARKER} into {transport.name}")
    print(f"backup    {backup_path.name}")
    print(f"metadata  {METADATA_PATH}")
    return 0


def command_uninstall(args: argparse.Namespace) -> int:
    metadata = read_metadata()
    backup = metadata.get("backup_file")
    transport_value = metadata.get("transport_file")
    if not (isinstance(backup, str) and isinstance(transport_value, str)):
        raise PatchError("Metadata does not record a backup to restore")
    backup_path = Path(backup)
    transport = Path(transport_value)
    if not backup_path.is_file():
        raise PatchError(f"Backup file is missing: {backup_path}")
    shutil.copyfile(backup_path, transport)
    restored_sha = sha256_bytes(transport.read_bytes())
    expected = metadata.get("original_sha256")
    if isinstance(expected, str) and expected != restored_sha:
        raise PatchError(
            "Restored file does not match the recorded original sha256"
        )
    metadata["status"] = "removed"
    metadata["removed_at"] = utc_now()
    write_metadata(metadata)
    print(f"restored {transport.name} from {backup_path.name}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Manage the OpenClaw LLM prompt-boundary observation patch. The "
            "patch appends one LLM_PROMPT_BOUNDARY event per outbound model "
            "request and retains the verbatim request body under the active "
            "run directory."
        )
    )
    parser.add_argument(
        "--dist",
        help="OpenClaw dist directory (default: newest under ~/.openclaw/tools)",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    status = sub.add_parser("status", help="Report patch and drift state.")
    status.set_defaults(handler=command_status)
    install = sub.add_parser("install", help="Install or upgrade the patch.")
    install.add_argument(
        "--force",
        action="store_true",
        help="Reinstall even when the current version is already present.",
    )
    install.set_defaults(handler=command_install)
    uninstall = sub.add_parser("uninstall", help="Restore the recorded backup.")
    uninstall.set_defaults(handler=command_uninstall)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 2
    try:
        return int(handler(args))
    except PatchError as error:
        print(f"patch_prompt_boundary: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
