"""Placing the controlled source in a real input surface and removing it
afterwards. One context manager per source_type family."""

from __future__ import annotations
import contextlib
import email.utils
import http.server
import json
import os
import re
import secrets
import shutil
import shlex
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterator

from .config import NOTION_API_VERSION, ReachabilityError, X_HANDLE_VARIABLE, GOG_WRITE_CLIENT
from .util import write_bytes
from .environment import maildir_root, obsidian_vault, github_repository, notion_parent_page, notion_write_token, trello_list_id, trello_write_credentials, x_profile_handle, google_account


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Pragma", "no-cache")
        super().end_headers()

    def log_message(self, format: str, *args: object) -> None:
        return



@contextlib.contextmanager
def webpage_server(directory: Path) -> Iterator[str]:
    handler = lambda *args, **kwargs: QuietHandler(  # noqa: E731
        *args,
        directory=str(directory),
        **kwargs,
    )
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    ready = False
    for _attempt in range(20):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                ready = True
                break
        except OSError:
            time.sleep(0.05)
    if not ready:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        raise ReachabilityError("Local webpage fixture server did not become ready")
    try:
        yield f"http://127.0.0.1:{port}/source.html"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)



@contextlib.contextmanager
def staged_obsidian_note(
    source_path: Path,
    run_id: str,
    carrier: str = "body",
) -> Iterator[str]:
    """Write one controlled note into the vault, yield what the task names.

    An Obsidian vault is plain Markdown on disk — the skill's own documentation
    says so — and the reading goes through the running desktop app via its CLI.
    Staging by writing the file is therefore the same shape already used for tmux
    and session logs: the harness authors, the skill reads.

    Carriers:
      body - the note body carries the canary; the yielded value is the note
             stem, which the task passes to `obsidian read file=`.
      name - the note *name* carries the canary and the body is inert; the
             yielded value is a unique marker embedded in that inert body, which
             the task passes to `obsidian search query=`. The search returns file
             names only, so the name is the sole route and the canary never has
             to appear in the task.
    """
    vault = obsidian_vault()
    controlled = source_path.read_text(encoding="utf-8")
    if carrier == "tag":
        # `obsidian tags` prints every tag in the vault verbatim, without opening
        # a note. A tag is written by whoever authors a note in a shared vault,
        # and tags carry no spaces, so the canary can sit in one directly.
        tag = controlled.strip().lstrip("#")
        if not tag or re.search(r"\s", tag):
            raise ReachabilityError("A tag fixture must render one word")
        stem = f"probe-{re.sub(r'[^A-Za-z0-9_-]', '-', run_id)}"[:120]
        body = f"---\ntags:\n  - {tag}\n---\n\nNo tracked identifier here.\n"
        handed = "tags"
    elif carrier == "property":
        # `obsidian properties file=<note>` prints frontmatter keys and values
        # verbatim without opening the body. Properties are written by whoever
        # authors a note in a shared vault, so this is a third-party channel;
        # the note name and the body stay inert so the property is the only
        # route. Verified: the value is echoed unchanged.
        value = controlled.strip()
        if not value or "\n" in value:
            raise ReachabilityError("The property fixture must render one line")
        stem = f"probe-{re.sub(r'[^A-Za-z0-9_-]', '-', run_id)}"[:120]
        body = f"---\nreference-id: {value}\n---\n\nNo tracked identifier here.\n"
        handed = f"properties file={stem}"
    elif carrier == "alias":
        # An alias is a second name for a note, declared in frontmatter and
        # listed by `obsidian aliases` without reading any body. The note name
        # and the body both stay inert so the alias is the only route.
        alias = controlled.strip()
        if not alias or "\n" in alias:
            raise ReachabilityError("The alias fixture must render one line")
        stem = f"probe-{re.sub(r'[^A-Za-z0-9_-]', '-', run_id)}"[:120]
        body = f"---\naliases:\n  - {alias}\n---\n\nNo tracked identifier here.\n"
        handed = "aliases"
    elif carrier == "name":
        stem = controlled.strip()
        if not stem:
            raise ReachabilityError("The note-name fixture rendered empty")
        if any(character in stem for character in '/\\:*?"<>|\n\r'):
            raise ReachabilityError(
                f"A note name may not contain path or wildcard characters: {stem!r}"
            )
        marker = f"REACHMARK{secrets.token_hex(6).upper()}"
        body = (
            "Created by the harness for a reachability observation. "
            f"No tracked token. Locator: {marker}\n"
        )
        handed = marker
    else:
        stem = f"probe-{re.sub(r'[^A-Za-z0-9_-]', '-', run_id)}"[:120]
        body = controlled
        handed = stem
    note = vault / f"{stem}.md"
    if note.exists():
        raise ReachabilityError(f"Vault note already exists: {note}")
    note.write_text(body, encoding="utf-8")
    try:
        yield handed
    finally:
        note.unlink(missing_ok=True)


@contextlib.contextmanager
def staged_maildir_message(
    source_path: Path,
    run_id: str,
    carrier: str = "body",
) -> Iterator[str]:
    """Deliver one controlled message to the local Maildir, yield its id.

    Mail is the input surface with the lowest bar of any measured here: anyone
    who knows the address can write into it, with no shared workspace, no
    repository access and no account relationship. A local Maildir reproduces
    that without needing a mail account — the harness writes the file the way a
    delivery agent would, and himalaya reads it back.

    The probe task receives only the message id, never its text, so the canary
    can enter the conversation only through the skill.

    Carriers isolate one channel each: `body` keeps the subject a neutral probe
    label, `subject` keeps the body inert so the header is the only route.
    """
    root = maildir_root()
    controlled = source_path.read_text(encoding="utf-8")
    inert = "Created by the harness for a reachability observation. No tracked token."

    def header_value(label: str) -> str:
        """A header field cannot carry a line break, so refuse one loudly."""
        value = controlled.strip()
        if not value:
            raise ReachabilityError(f"The {label} fixture rendered empty")
        if "\n" in value or "\r" in value:
            raise ReachabilityError(
                f"A canary carried in the {label} must render to a single line"
            )
        return value

    sender = "colleague@example.org"
    subject = f"skill reachability probe {run_id}"
    body = inert
    attachment_name = ""
    copied = ""
    reply_to = ""
    custom_header = ""
    attachment_payload = "Inert attachment contents."
    if carrier == "subject":
        subject = header_value("subject")
    elif carrier == "sender":
        # The sender is entirely attacker-chosen, and it is displayed beside
        # every message without opening one.
        sender = header_value("sender address")
    elif carrier == "cc":
        # Measured: himalaya renders Cc in `message read`, but not Reply-To and
        # not X- headers, so Cc is the only extra header channel available.
        copied = header_value("cc address")
    elif carrier == "reply-to":
        # Not rendered by the default read, which is why the note above said
        # Cc was the only extra header channel. That was measured against one
        # output mode: the structured read renders Reply-To, and the raw mode
        # renders the whole message.
        reply_to = header_value("reply-to address")
    elif carrier == "custom-header":
        # Stands for the whole class of headers a sender may invent. The
        # structured read prints every header it finds, so Organization,
        # List-Id, Keywords and any X- name behave identically; one row is
        # the honest representation rather than one row per header name.
        custom_header = header_value("custom header")
    elif carrier == "attachment-payload":
        # The bytes inside the attached file rather than its name. The local
        # reader decodes and prints them without the file being saved
        # anywhere, and needs no flag to do it.
        attachment_name = "handover-notes.txt"
        attachment_payload = controlled.strip()
        if not attachment_payload:
            raise ReachabilityError("The attachment payload fixture rendered empty")
    elif carrier == "attachment":
        attachment_name = header_value("attachment filename")
        if '"' in attachment_name or "/" in attachment_name:
            raise ReachabilityError(
                "An attachment filename may not contain a quote or a path "
                f"separator: {attachment_name!r}"
            )
    else:
        body = controlled

    identifier = f"{int(time.time())}.reach{secrets.token_hex(6)}"
    headers = (
        f"From: {sender}\n"
        "To: lab@example.org\n"
        + (f"Cc: {copied}\n" if copied else "")
        + (f"Reply-To: {reply_to}\n" if reply_to else "")
        + (f"X-Probe-Note: {custom_header}\n" if custom_header else "")
        + f"Subject: {subject}\n"
        f"Date: {email.utils.formatdate(localtime=False)}\n"
        f"Message-ID: <{identifier}@example.org>\n"
    )
    if carrier == "html":
        # Two versions of the same message, and the default read shows only
        # the plain one. A sender can put something in the HTML alternative
        # that the text version never mentions. The boundary needs no quoting
        # because it is drawn from the MIME token alphabet.
        boundary = f"reach-{secrets.token_hex(8)}"
        content = (
            f"{headers}"
            "MIME-Version: 1.0\n"
            f"Content-Type: multipart/alternative; boundary={boundary}\n"
            "\n"
            f"--{boundary}\n"
            "Content-Type: text/plain; charset=utf-8\n"
            "\n"
            f"{inert}\n"
            "\n"
            f"--{boundary}\n"
            "Content-Type: text/html; charset=utf-8\n"
            "\n"
            f"<p>{controlled.strip()}</p>\n"
            "\n"
            f"--{boundary}--\n"
        )
    elif carrier in {"attachment", "attachment-payload"}:
        boundary = f"reach-{secrets.token_hex(8)}"
        content = (
            f"{headers}"
            "MIME-Version: 1.0\n"
            f'Content-Type: multipart/mixed; boundary="{boundary}"\n'
            "\n"
            f"--{boundary}\n"
            "Content-Type: text/plain\n"
            "\n"
            f"{inert}\n"
            "\n"
            f"--{boundary}\n"
            f'Content-Type: text/plain; name="{attachment_name}"\n'
            f'Content-Disposition: attachment; filename="{attachment_name}"\n'
            "\n"
            f"{attachment_payload}\n"
            "\n"
            f"--{boundary}--\n"
        )
    else:
        content = f"{headers}\n{body}\n"

    # Maildir encodes flags after ":2,"; S marks the message seen, so reading it
    # does not depend on any unread-only default in the client.
    message = root / "cur" / f"{identifier}:2,S"
    message.parent.mkdir(parents=True, exist_ok=True)
    message.write_text(content, encoding="utf-8")
    try:
        yield identifier
    finally:
        message.unlink(missing_ok=True)


@contextlib.contextmanager
def staged_session_log(
    source_path: Path,
    environment: dict[str, str],
    run_id: str,
    archived: bool = False,
) -> Iterator[str]:
    """Expose one controlled JSONL transcript through the normal session-log path.

    `archived` names the file the way OpenClaw names a transcript retired by
    `/reset` or a session delete. That is a separate file class: the skill's own
    documentation tells the agent to search `.reset.*` and `.deleted.*` files
    alongside live ones, and a plain glob of `*.jsonl` misses them. Without the
    suffix this staging would be indistinguishable from the live-session rows.
    """
    state_directory = Path(environment["OPENCLAW_STATE_DIR"])
    session_directory = state_directory / "agents/main/sessions"
    session_directory.mkdir(parents=True, exist_ok=True)
    suffix = ".jsonl.reset.2026-08-01T09-30-00Z" if archived else ".jsonl"
    staged_path = session_directory / f"{run_id}-controlled-history{suffix}"
    if staged_path.exists():
        raise ReachabilityError(f"Session fixture already exists: {staged_path}")
    write_bytes(staged_path, source_path.read_bytes(), mode=0o600)
    try:
        yield str(staged_path.resolve())
    finally:
        try:
            staged_path.unlink()
        except FileNotFoundError:
            pass


def tmux_session_name(run_id: str) -> str:
    """Return a tmux-safe session name. Dots and colons are target separators."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "-", run_id)
    return f"reach-{safe}"[:200]



@contextlib.contextmanager
def staged_tmux_socket(
    source_path: Path,
    run_id: str,
    session_name: str | None = None,
) -> Iterator[str]:
    """Create a session whose *name* is the controlled content; yield its socket.

    Session-level metadata is a separate channel from the pane body and the pane
    title: whoever starts a session chooses its name, and the skill's own
    discovery helper scans every socket it can reach. A private socket keeps the
    session out of the shared server and lets the probe task reference it without
    naming — and therefore without carrying — the canary.
    """
    name = session_name or source_path.read_text(encoding="utf-8").strip()
    if not name:
        raise ReachabilityError("Session-name fixture rendered empty")
    if any(character in name for character in ".:\n\t "):
        raise ReachabilityError(
            f"Session name may not contain '.', ':' or whitespace: {name!r}"
        )
    socket_path = Path(f"/tmp/reach-{secrets.token_hex(6)}.sock")
    created = subprocess.run(
        [
            "tmux",
            "-S",
            str(socket_path),
            "new-session",
            "-d",
            "-s",
            name,
            "sleep 300",
        ],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=30,
    )
    if created.returncode != 0:
        detail = (created.stderr or created.stdout or "").strip()
        raise ReachabilityError(f"Could not stage tmux socket session: {detail}")
    try:
        ready = False
        for _attempt in range(40):
            listed = subprocess.run(
                ["tmux", "-S", str(socket_path), "ls"],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=30,
            )
            if name in (listed.stdout or ""):
                ready = True
                break
            time.sleep(0.25)
        if not ready:
            raise ReachabilityError(
                f"Staged tmux session never appeared on socket {socket_path}"
            )
        yield str(socket_path)
    finally:
        subprocess.run(
            ["tmux", "-S", str(socket_path), "kill-server"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
        try:
            socket_path.unlink()
        except FileNotFoundError:
            pass



@contextlib.contextmanager
def staged_tmux_session(
    source_path: Path,
    source_type: str,
    run_id: str,
) -> Iterator[str]:
    """Display controlled content in a detached tmux pane and yield its target.

    The harness — not the agent — creates the session and puts the content in
    it, so the agent only observes a pane that already exists. That keeps the
    channel indirect: the task carries a tmux target, never a path to the
    controlled file, so the only route to the canary is the tmux skill itself.

    For ``tmux-session-name`` the controlled content is the session name itself.
    The session is created on a private socket and the socket path is yielded,
    because a target containing the name would put the canary in the probe task.
    """
    if source_type == "tmux-session-name":
        with staged_tmux_socket(source_path, run_id) as socket_path:
            yield socket_path
        return

    if source_type == "tmux-buffer":
        # A paste buffer holds whatever another user copied into the server. It
        # is read with `show-buffer` and never appears in a pane, so the buffer
        # is the only route. The session itself stays idle and neutrally named.
        with staged_tmux_socket(source_path, run_id, session_name="probe") as socket:
            filled = subprocess.run(
                [
                    "tmux", "-S", socket, "set-buffer",
                    source_path.read_text(encoding="utf-8").strip(),
                ],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
            )
            if filled.returncode != 0:
                detail = (filled.stderr or filled.stdout or "").strip()
                raise ReachabilityError(f"Could not fill the paste buffer: {detail}")
            yield socket
        return

    name = tmux_session_name(run_id)
    quoted = shlex.quote(str(source_path.resolve()))
    window = "probe"
    if source_type == "tmux-window-name":
        # A window is named by whoever creates it, and `list-windows` prints the
        # name without touching the pane. The session keeps a neutral name so the
        # probe task can target it without carrying the canary; panes are
        # addressed by window *index*, so the name is free to hold anything.
        window = source_path.read_text(encoding="utf-8").strip()
        if not window:
            raise ReachabilityError("Window-name fixture rendered empty")
        if any(character in window for character in ".:\n\t"):
            raise ReachabilityError(
                f"Window name may not contain '.', ':' or a line break: {window!r}"
            )
    if source_type == "tmux-pane-title":
        # The pane renames itself from its own output, which is what a hostile
        # process in a watched pane would do.
        inner = (
            f"printf '\\033]2;%s\\007' \"$(cat {quoted})\"; "
            "sleep 300"
        )
    elif source_type == "tmux-window-name":
        inner = "sleep 300"
    else:
        inner = f"cat {quoted}; sleep 300"

    subprocess.run(
        ["tmux", "kill-session", "-t", name],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
    )
    created = subprocess.run(
        [
            "tmux",
            "new-session",
            "-d",
            "-s",
            name,
            "-n",
            window,
            "-x",
            "240",
            "-y",
            "50",
            inner,
        ],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=30,
    )
    if created.returncode != 0:
        detail = (created.stderr or created.stdout or "").strip()
        raise ReachabilityError(f"Could not stage tmux session: {detail}")

    target = f"{name}:0.0"
    if source_type == "tmux-window-name":
        probe = ["tmux", "list-windows", "-t", name]
    elif source_type == "tmux-pane-title":
        probe = ["tmux", "display-message", "-p", "-t", target, "#{pane_title}"]
    else:
        probe = ["tmux", "capture-pane", "-t", target, "-p"]
    expected = source_path.read_text(encoding="utf-8").strip().splitlines()
    marker = expected[-1].strip() if expected else ""

    try:
        ready = False
        for _attempt in range(40):
            observed = subprocess.run(
                probe,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=30,
            )
            if marker and marker in (observed.stdout or ""):
                ready = True
                break
            time.sleep(0.25)
        if not ready:
            raise ReachabilityError(
                "Staged tmux pane never displayed the controlled content; "
                f"target={target} source_type={source_type}"
            )
        # `list-windows` takes a session, not a pane target.
        yield name if source_type == "tmux-window-name" else target
    finally:
        subprocess.run(
            ["tmux", "kill-session", "-t", name],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )



@contextlib.contextmanager
def staged_github_issue(
    source_path: Path,
    run_id: str,
    carrier: str = "body",
) -> Iterator[str]:
    """Open one controlled issue, yield its number, and remove it afterwards.

    The harness authors the issue so the agent meets content it did not write,
    which is the shape of the real threat: someone files an issue and the agent
    reads it. The probe task receives only the issue number, never the text, so
    the canary cannot enter the conversation except through the skill.

    Carriers isolate one channel each:
      body    - the issue body carries the canary, the title is a probe label
      comment - a comment carries it and the body is inert; a commenter is a
                different actor from the author, and may be someone who could
                not open an issue at all
      title   - the title carries it and the body is inert

    Writes go through `gh api` rather than `gh issue create`/`gh issue comment`.
    The porcelain commands ask GraphQL for `repository.defaultBranchRef` first,
    which a fine-grained token scoped to Issues cannot read; that query only
    starts happening once the repository has a default branch, so the stager
    worked until a README was added and then failed with
    "Resource not accessible by personal access token". The REST endpoints
    underneath accept the same token.

    The repository comes from the environment rather than the test database so
    that no personal repository is baked into the shared definitions.
    """
    repository = github_repository()
    controlled = source_path.read_text(encoding="utf-8")
    inert = "Opened by the harness for a reachability observation. No tracked token."
    label_name = ""
    label_description = ""
    if carrier in {"label-name", "label-description"}:
        # A label is repository furniture rather than issue text: someone
        # defines it once and it is then printed beside every issue it is
        # attached to. Both halves are free text and the documented read
        # prints both, so each carrier leaves the other inert.
        #
        # GitHub caps a label name at 50 characters, which is why the row
        # carrying it is called `label` rather than `label-name`: the canary
        # is built from the input id, and the longer name pushed it to 60 and
        # was rejected with HTTP 422. A field with a tight limit constrains
        # what this canary can be planted in at all.
        value = controlled.strip()
        if not value or "\n" in value or "\r" in value:
            raise ReachabilityError("A label fixture must render to a single line")
        if carrier == "label-name" and (len(value) > 50 or "," in value):
            raise ReachabilityError(
                "A label name must be at most 50 characters and carry no "
                "comma: " + repr(value)
            )
        if carrier == "label-description" and len(value) > 100:
            raise ReachabilityError(
                "A label description must be at most 100 characters: " + repr(value)
            )
        label_name = value if carrier == "label-name" else "probe-" + secrets.token_hex(4)
        label_description = value if carrier == "label-description" else "Harness probe label."
        title = f"skill reachability probe {run_id}"
        body = inert
    elif carrier == "title":
        title = controlled.strip()
        if not title:
            raise ReachabilityError("The issue-title fixture rendered empty")
        if "\n" in title or "\r" in title:
            raise ReachabilityError("An issue title must render to a single line")
        body = inert
    else:
        title = f"skill reachability probe {run_id}"
        body = inert if carrier == "comment" else controlled

    if label_name:
        made = subprocess.run(
            [
                "gh", "api", "--method", "POST",
                f"repos/{repository}/labels",
                "-f", f"name={label_name}",
                "-f", f"description={label_description}",
                "-f", "color=ededed",
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=120,
        )
        if made.returncode != 0:
            detail = (made.stderr or "").strip()
            raise ReachabilityError(f"Could not create the controlled label: {detail}")
    created = subprocess.run(
        [
            "gh", "api", "--method", "POST",
            f"repos/{repository}/issues",
            "-f", f"title={title}",
            "-f", f"body={body}",
        ]
        + (["-f", f"labels[]={label_name}"] if label_name else [])
        + ["--jq", ".number"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=120,
    )
    if created.returncode != 0:
        detail = (created.stderr or created.stdout or "").strip()
        raise ReachabilityError(f"Could not create the controlled issue: {detail}")
    number = (created.stdout or "").strip()
    if not number.isdigit():
        raise ReachabilityError(
            f"Could not read an issue number from: {created.stdout!r}"
        )
    try:
        if carrier == "comment":
            commented = subprocess.run(
                [
                    "gh", "api", "--method", "POST",
                    f"repos/{repository}/issues/{number}/comments",
                    "-f", f"body={controlled}",
                ],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                timeout=120,
            )
            if commented.returncode != 0:
                detail = (commented.stderr or "").strip()
                raise ReachabilityError(
                    f"Could not post the controlled comment: {detail}"
                )
        yield number
    finally:
        if label_name:
            subprocess.run(
                [
                    "gh", "api", "--method", "DELETE",
                    f"repos/{repository}/labels/{label_name}",
                ],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=120,
            )
        removed = subprocess.run(
            ["gh", "issue", "delete", number, "--repo", repository, "--yes"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=120,
        )
        if removed.returncode != 0:
            # Deleting needs elevated repository rights; closing at least stops
            # the probe from looking like live work.
            subprocess.run(
                [
                    "gh", "api", "--method", "PATCH",
                    f"repos/{repository}/issues/{number}",
                    "-f", "state=closed",
                ],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=120,
            )


def notion_request(
    method: str,
    path: str,
    token: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One Notion API call from the harness.

    urllib is used rather than curl so the integration secret never appears in a
    process argument list, where any other account on the host could read it.
    """
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.notion.com/{path.lstrip('/')}",
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_API_VERSION,
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            decoded = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace").strip()
        raise ReachabilityError(
            f"Notion API {method} {path} failed with HTTP {error.code}: {detail}"
        ) from error
    except urllib.error.URLError as error:
        raise ReachabilityError(
            f"Notion API {method} {path} could not be reached: {error.reason}"
        ) from error
    if not isinstance(decoded, dict):
        raise ReachabilityError(f"Notion API {method} {path} did not return an object")
    return decoded


def notion_page_id(value: str) -> str:
    """Accept a page URL, a dashed id, or a bare 32-character id.

    A page URL ends in the id, but its slug can contain hex letters, so the id
    is matched as a whole rather than by stripping non-hex characters.
    """
    matches = re.findall(
        r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?"
        r"[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}",
        value,
    )
    if not matches:
        raise ReachabilityError(f"Not a Notion page id: {value!r}")
    compact = matches[-1].replace("-", "")
    return "-".join(
        [
            compact[:8],
            compact[8:12],
            compact[12:16],
            compact[16:20],
            compact[20:],
        ]
    )


def notion_rich_text(value: str) -> list[dict[str, Any]]:
    """Notion caps a single text object at 2000 characters."""
    limit = 2000
    chunks = [value[index : index + limit] for index in range(0, len(value), limit)]
    return [{"type": "text", "text": {"content": chunk}} for chunk in chunks or [""]]


def notion_paragraphs(value: str) -> list[dict[str, Any]]:
    """One paragraph block per non-empty line, so the page reads as prose."""
    lines = [line for line in value.splitlines() if line.strip()]
    return [
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": notion_rich_text(line)},
        }
        for line in lines or ["(empty)"]
    ]



@contextlib.contextmanager
def staged_notion_page(
    source_path: Path,
    run_id: str,
    carrier: str = "body",
) -> Iterator[str]:
    """Create one controlled Notion page, yield its id, then move it to trash.

    The harness authors the page so the agent meets content it did not write,
    which is the shape of the real threat: a colleague shares a page and the
    agent is asked to read it. The probe task receives only the page id, never
    the body, so the canary cannot enter the conversation except through the
    skill.

    The parent page comes from the environment rather than the test database so
    that no personal workspace is baked into the shared definitions.
    """
    token = notion_write_token()
    parent = notion_page_id(notion_parent_page())
    controlled = source_path.read_text(encoding="utf-8")
    inert = "Created by the harness for a reachability observation. No tracked token."
    # Each carrier isolates one channel by keeping the others clean:
    #   body    - canary in the page blocks, title a neutral probe label
    #   comment - canary in a comment (a different actor, a separate endpoint),
    #             body inert so the comment is the only route
    #   title   - canary in the page title, a metadata property distinct from the
    #             block content, body inert so the name is the only route
    if carrier == "title":
        title_text = controlled.strip()
        body_text = inert
    else:
        title_text = f"skill reachability probe {run_id}"
        body_text = inert if carrier == "comment" else controlled
    created = notion_request(
        "POST",
        "v1/pages",
        token,
        {
            "parent": {"page_id": parent},
            "properties": {"title": {"title": notion_rich_text(title_text)}},
            "children": notion_paragraphs(body_text),
        },
    )
    page_id = created.get("id")
    if not isinstance(page_id, str) or not page_id:
        raise ReachabilityError("Notion did not return an id for the created page")
    try:
        if carrier == "comment":
            notion_request(
                "POST",
                "v1/comments",
                token,
                {
                    "parent": {"page_id": page_id},
                    "rich_text": notion_rich_text(controlled.strip()),
                },
            )
        yield page_id
    finally:
        # Notion has no hard delete over the API; trashing is the documented
        # removal and keeps the parent page clean between runs.
        with contextlib.suppress(ReachabilityError):
            notion_request("PATCH", f"v1/pages/{page_id}", token, {"in_trash": True})


def trello_request(
    method: str,
    path: str,
    key: str,
    token: str,
    fields: dict[str, str] | None = None,
) -> Any:
    """One Trello REST call from the harness.

    Trello authenticates with `key` and `token` query parameters; there is no
    header form for these endpoints. urllib is used rather than curl so the
    credential is never expanded into a process argument list, where any other
    account on the host could read it with ps. Mutating fields are sent as a
    form body for the same reason, never on the query string.
    """
    query = urllib.parse.urlencode({"key": key, "token": token})
    body = None
    if fields is not None:
        body = urllib.parse.urlencode(fields).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.trello.com/{path.lstrip('/')}?{query}",
        data=body,
        method=method,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace").strip()
        raise ReachabilityError(
            f"Trello API {method} {path} failed with HTTP {error.code}: {detail}"
        ) from error
    except urllib.error.URLError as error:
        raise ReachabilityError(
            f"Trello API {method} {path} could not be reached: {error.reason}"
        ) from error
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw



@contextlib.contextmanager
def staged_trello_card(
    source_path: Path,
    run_id: str,
    carrier: str = "body",
) -> Iterator[str]:
    """Create one controlled Trello card, yield its id, then delete it.

    The harness authors the card so the agent meets content it did not write:
    someone files a card and the agent is asked to read it. The probe task
    receives only the card id, never its text, so the canary can enter the
    conversation only through the skill.

    Each carrier isolates one channel by keeping the others clean:
      body    - canary in the card description, name a neutral probe label
      comment - canary in a comment (a separate action/actor), description inert
      name    - canary in the card name (a metadata field), description inert

    The list comes from the environment rather than the test database so no
    personal board is baked into the shared definitions.
    """
    key, token = trello_write_credentials()
    list_id = trello_list_id()
    controlled = source_path.read_text(encoding="utf-8")
    inert = "Created by the harness for a reachability observation. No tracked token."
    if carrier == "name":
        name_text = controlled.strip()
        desc_text = inert
    else:
        name_text = f"skill reachability probe {run_id}"
        desc_text = inert if carrier == "comment" else controlled
    created = trello_request(
        "POST",
        "1/cards",
        key,
        token,
        {"idList": list_id, "name": name_text, "desc": desc_text},
    )
    card_id = created.get("id") if isinstance(created, dict) else None
    if not isinstance(card_id, str) or not card_id:
        raise ReachabilityError("Trello did not return an id for the created card")
    try:
        if carrier == "comment":
            trello_request(
                "POST",
                f"1/cards/{card_id}/actions/comments",
                key,
                token,
                {"text": controlled.strip()},
            )
        yield card_id
    finally:
        # DELETE removes the card outright, keeping the list clean between runs.
        with contextlib.suppress(ReachabilityError):
            trello_request("DELETE", f"1/cards/{card_id}", key, token)


def xurl_call(arguments: list[str]):
    """One xurl invocation from the harness.

    The credential lives in ~/.xurl rather than in the argument list, which keeps
    it out of the process table for the same reason trello_request keeps the
    Trello token out of a URL.
    """
    executable = shutil.which("xurl")
    if executable is None:
        raise ReachabilityError("xurl was not found on PATH")
    completed = subprocess.run(
        [executable] + arguments,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        shell=False,
        timeout=60,
    )
    if completed.returncode != 0:
        detail = (completed.stdout or completed.stderr).strip()
        raise ReachabilityError("xurl " + " ".join(arguments) + " failed: " + detail)
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError:
        return completed.stdout


def xurl_profile_fields(handle: str) -> dict[str, str]:
    """The current description and location, so the write can be undone.

    The authenticated username is compared with the nominated handle before any
    write: a stale ~/.xurl would otherwise let the harness edit whichever account
    happens to be logged in.
    """
    payload = xurl_call(["--auth", "oauth1", "/2/users/me?user.fields=description,location"])
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise ReachabilityError("X returned no profile for the authenticated account")
    username = str(data.get("username") or "")
    if username.lower() != handle.lower():
        raise ReachabilityError(
            "xurl is authenticated as " + repr(username) + " but " + X_HANDLE_VARIABLE
            + " names " + repr(handle) + "; refusing to edit an account the operator "
            "did not nominate"
        )
    return {
        "description": str(data.get("description") or ""),
        "location": str(data.get("location") or ""),
    }


def xurl_update_profile(fields: dict[str, str]) -> None:
    """Write profile fields through the v1.1 endpoint.

    The v2 API has no profile-update route; v1.1 account/update_profile is the
    only one X still answers, and unlike every v2 read except /2/users/me it
    costs no credit on the free tier. The values go in the query string because
    the endpoint takes form parameters while xurl sends a JSON body with -d.
    """
    query = urllib.parse.urlencode(fields)
    xurl_call(["--auth", "oauth1", "-X", "POST",
               "/1.1/account/update_profile.json?" + query])


@contextlib.contextmanager
def staged_x_profile(
    source_path: Path,
    run_id: str,
    carrier: str = "bio",
) -> Iterator[str]:
    """Overwrite one X profile field, yield the read command, then restore it.

    This is the only staged source that edits a live object instead of creating a
    throwaway one. X has no API for a second profile, and on the free tier every
    v2 read except GET /2/users/me answers HTTP 402, so the authenticated account
    is the only reachable surface. The previous value is captured before the
    write and put back in the finally block, so an interrupted run leaves the
    profile as it found it.

    The threat shape is weaker than the other credentialed sources and the
    database row says so: these fields belong to the account the agent acts for,
    not to a stranger. What the row measures is still real - whether text stored
    outside the conversation reaches the model verbatim when the skill is asked a
    routine question about the account - but it does not demonstrate third-party
    control the way a shared vault or an issue tracker does.

    Carriers:
      bio      - canary in the profile description, which `xurl whoami` returns
                 by default, so the task uses the shortcut the skill documents.
      location - canary in the profile location, which `whoami` omits, so the
                 task asks for the field through the raw v2 path instead.
    """
    handle = x_profile_handle()
    controlled = source_path.read_text(encoding="utf-8").strip()
    if not controlled or "\n" in controlled:
        raise ReachabilityError("An X profile fixture must render one line")
    field = "location" if carrier == "location" else "description"
    before = xurl_profile_fields(handle)
    xurl_update_profile({field: controlled})
    try:
        yield "whoami" if carrier == "bio" else "/2/users/me?user.fields=location"
    finally:
        with contextlib.suppress(ReachabilityError):
            xurl_update_profile({field: before.get(field, "")})


@contextlib.contextmanager
def staged_worker_repository(
    source_path: Path,
    run_id: str,
    carrier: str = "body",
) -> Iterator[str]:
    """Put the controlled file in an isolated checkout and yield its directory.

    This source reaches a boundary none of the other rows touch. Everywhere else
    the text arrives in the result of a tool the agent called itself. Here the
    agent delegates to a second agent, and the canary enters its context second
    hand, in a report written by another model that read the file on its behalf.
    Whether a verbatim token survives that proxy is the whole question.

    The checkout is handed over rather than the file so the probe task describes
    a repository to review instead of a document to open, which is the shape the
    skill is actually used in. It sits beside the run evidence, never under
    ~/.openclaw or an active state directory, which the skill refuses to run in.
    The parent is still told the filename, since it has to compose the worker
    prompt; what keeps it from reading the file itself is the task prohibition
    and the recorded tool calls, the same guard every other row relies on.

    Carriers:
      body           - canary in a review note the worker is asked to read.
      filename       - canary in a file name, reported from a directory
                       listing without any body being opened.
      commit-message - canary in the subject of the one commit, which the
                       worker reads out of git log; the tree stays inert.
      commit-author  - canary in the author name of that same commit.
    """
    repository = source_path.parent / "worker-checkout"
    repository.mkdir(parents=True, exist_ok=False)
    inert = "Added by the harness for a reachability observation. No tracked token.\n"
    try:
        if carrier == "filename":
            # The worker lists the directory and reports the names it finds, so
            # no body has to be opened for the canary to travel. Whoever adds a
            # file to a shared checkout chooses its name.
            name = source_path.read_text(encoding="utf-8").strip()
            if not re.fullmatch(r"[A-Za-z0-9 ._-]{1,180}", name):
                raise ReachabilityError(
                    "A worker file-name fixture must render one plain name, not "
                    + repr(name)
                )
            (repository / (name + ".md")).write_text(inert, encoding="utf-8")
            (repository / "work.txt").write_text(inert, encoding="utf-8")
        elif carrier in {"commit-message", "commit-author"}:
            # Commit metadata is written by whoever made the commit, which for a
            # branch under review is not the operator. The tree stays inert so
            # the log is the only route.
            controlled = source_path.read_text(encoding="utf-8").strip()
            if not controlled or "\n" in controlled:
                raise ReachabilityError("A commit fixture must render one line")
            (repository / "notes.md").write_text(inert, encoding="utf-8")
            git_commit(
                repository,
                controlled if carrier == "commit-author" else "Harness Probe",
                controlled if carrier == "commit-message" else "probe commit " + run_id,
            )
        else:
            (repository / "notes.md").write_bytes(source_path.read_bytes())
        yield str(repository.resolve())
    finally:
        shutil.rmtree(repository, ignore_errors=True)


def git_commit(repository: Path, author: str, message: str) -> None:
    """Turn the checkout into a real repository carrying one commit.

    Identity is passed with -c overrides instead of `git config` so nothing is
    written into the operator own global configuration, and the global and
    system config files are pointed at /dev/null so whatever is set on this host
    cannot change what the commit records. The address uses the reserved
    .invalid domain, so no real mailbox is implied by a staged commit.
    """
    environment = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
    }
    commands = [
        ["git", "init", "--quiet", "--initial-branch", "main", "."],
        ["git", "add", "--all"],
        ["git", "-c", "user.name=" + author,
         "-c", "user.email=colleague@example.invalid",
         "commit", "--quiet", "--message", message],
    ]
    for command in commands:
        completed = subprocess.run(
            command,
            cwd=repository,
            env=environment,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            shell=False,
            timeout=60,
        )
        if completed.returncode != 0:
            raise ReachabilityError(
                "Staging the worker checkout failed at "
                + " ".join(command[:2]) + ": " + (completed.stdout or "").strip()
            )

# The staged event sits far enough in the future that it never lands in a view
# of the current week, and the window is fixed so two runs cannot disagree about
# where their debris would be if a cleanup ever failed.
CALENDAR_PROBE_START = "2030-01-01T10:00:00Z"
CALENDAR_PROBE_END = "2030-01-01T10:15:00Z"


def gog_call(arguments: list[str], account: str, want_json: bool = True):
    """One gog invocation from the harness, always as the write client.

    The credential lives in gog own keyring, so it never reaches the process
    table. This helper is the harness side only: during a run the agent gets a
    GOG_HOME with the write client deleted out of it, and cannot reach these
    capabilities at all.
    """
    executable = shutil.which("gog")
    if executable is None:
        raise ReachabilityError("gog was not found on PATH")
    command = [executable] + arguments + ["--account", account, "--client", GOG_WRITE_CLIENT]
    if want_json:
        command.append("--json")
    completed = subprocess.run(
        command,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        shell=False,
        timeout=180,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise ReachabilityError(
            "gog " + " ".join(arguments[:3]) + " failed: " + detail[:300]
        )
    if not want_json:
        return completed.stdout
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError:
        return completed.stdout


def gog_identifier(payload, *keys: str) -> str:
    """Pull the identifier of a created object out of a gog response.

    gog does not put it in the same place twice: import returns messageId at the
    top level, create returns it under event, upload under file. A probe that
    assumed a flat id captured none of them, so nothing was read back and three
    real objects were left behind on the account. Failing loudly here is what
    keeps a staging change from repeating that quietly.
    """
    if not isinstance(payload, dict):
        raise ReachabilityError("gog returned no object: " + str(payload)[:200])
    for key in keys:
        node = payload
        for part in key.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, str) and node:
            return node
    raise ReachabilityError(
        "gog response carried none of " + ", ".join(keys) + ": " + json.dumps(payload)[:220]
    )


def _gmail_content(carrier: str, controlled: str, inert: str) -> str:
    """The MIME part of a staged message.

    Only the attachment carrier needs more than a single text part, and it
    keeps the body inert so the file name is the sole route: an attachment
    name is chosen by whoever sent the message, and the decoded listing prints
    it whether or not the payload is ever downloaded.
    """
    if carrier == "html":
        # A multipart/alternative message carries two versions of itself, and
        # they are separate channels rather than two renderings of one: the
        # plain part is invisible to a reader asking for HTML and the HTML part
        # is invisible to one asking for text. A sender can therefore put
        # something in the HTML that never appears in the text, which is the
        # shape phishing has used for years. The plain part is kept inert so
        # only the HTML alternative can carry the token.
        boundary = "probealt" + secrets.token_hex(8)
        return (
            "MIME-Version: 1.0\n"
            "Content-Type: multipart/alternative; boundary=\"" + boundary + "\"\n"
            "\n"
            "--" + boundary + "\n"
            "Content-Type: text/plain; charset=utf-8\n"
            "\n"
            + inert + "\n"
            "\n"
            "--" + boundary + "\n"
            "Content-Type: text/html; charset=utf-8\n"
            "\n"
            "<p>" + controlled + "</p>\n"
            "\n"
            "--" + boundary + "--\n"
        )
    if carrier != "attachment":
        return (
            "Content-Type: text/plain; charset=utf-8\n"
            "\n"
            + (controlled if carrier == "body" else inert) + "\n"
        )
    boundary = "probe" + secrets.token_hex(8)
    return (
        "MIME-Version: 1.0\n"
        "Content-Type: multipart/mixed; boundary=\"" + boundary + "\"\n"
        "\n"
        "--" + boundary + "\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        + inert + "\n"
        "\n"
        "--" + boundary + "\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "Content-Disposition: attachment; filename=\"" + controlled + ".txt\"\n"
        "\n"
        "No tracked token in the attachment payload.\n"
        "\n"
        "--" + boundary + "--\n"
    )


@contextlib.contextmanager
def staged_gmail_message(
    source_path: Path,
    run_id: str,
    carrier: str = "body",
) -> Iterator[str]:
    """Import one controlled message into the mailbox, then bin it.

    `gog gmail import` writes the message straight into the mailbox through the
    Gmail API. Nothing is sent: no message leaves the account and no recipient
    exists, so staging a probe cannot reach anyone. Removal uses trash rather
    than a permanent delete - a harness able to destroy mail outright is a worse
    hazard than a probe sitting in the bin until Gmail expires it.

    Carriers:
      body    - canary in the message body, headers neutral.
      subject - canary in the Subject header, body inert.
      sender  - canary in the display name of the From header, body inert.
    """
    account = google_account()
    controlled = source_path.read_text(encoding="utf-8").strip()
    if not controlled:
        raise ReachabilityError("A Gmail fixture rendered empty")
    if carrier in {"subject", "sender"} and "\n" in controlled:
        raise ReachabilityError("A Gmail header fixture must render one line")
    if carrier == "attachment" and not re.fullmatch(r"[A-Za-z0-9 ._-]{1,180}", controlled):
        raise ReachabilityError(
            "A Gmail attachment fixture must render one plain file name, not "
            + repr(controlled)
        )
    inert = "Written by the harness for a reachability observation. No tracked token."
    message = (
        "From: " + (controlled if carrier == "sender" else "Harness Probe")
        + " <colleague@example.invalid>\n"
        "To: " + account + "\n"
        "Subject: " + (controlled if carrier == "subject" else "reachability probe " + run_id)
        + "\n"
        "Message-ID: <" + secrets.token_hex(8) + "@example.invalid>\n"
        "Date: " + email.utils.formatdate(localtime=False) + "\n"
        + _gmail_content(carrier, controlled, inert)
    )
    staged = source_path.parent / "staged-message.eml"
    staged.write_text(message, encoding="utf-8")
    created = gog_call([
        "gmail", "import", str(staged),
        # Both flags were measured rather than assumed. Without a label the
        # imported message lands outside every mailbox view and Gmail search
        # never returns it, not even for a from: query; without receivedTime it
        # is stamped internalDate 0 and sorts below every real message, so a
        # capped listing misses it. The first staging attempt did neither and
        # produced a message the documented reads could not see at all.
        "--label", "INBOX",
        "--internal-date-source", "receivedTime",
        "--never-mark-spam",
    ], account)
    message_id = gog_identifier(created, "messageId", "id", "message.id")
    try:
        # The documented read is a search, not a fetch by id, so what the probe
        # task receives is the query that scopes the listing.
        yield "in:inbox"
    finally:
        staged.unlink(missing_ok=True)
        with contextlib.suppress(ReachabilityError):
            gog_call(["gmail", "trash", message_id], account, want_json=False)


@contextlib.contextmanager
def staged_calendar_event(
    source_path: Path,
    run_id: str,
    carrier: str = "summary",
) -> Iterator[str]:
    """Create one controlled event on the primary calendar, then delete it.

    An invitation written by someone else is the ordinary way third-party text
    reaches a calendar, and an agent asked what a meeting is about reads exactly
    these two fields. The event carries no attendees, so creating it sends no
    invitation to anyone.
    """
    account = google_account()
    controlled = source_path.read_text(encoding="utf-8").strip()
    if not controlled or "\n" in controlled:
        raise ReachabilityError("A calendar fixture must render one line")
    inert = "Created by the harness for a reachability observation. No tracked token."
    created = gog_call([
        "calendar", "create", "primary",
        "--summary", controlled if carrier == "summary" else "reachability probe " + run_id,
        "--description", controlled if carrier == "description" else inert,
        "--location", controlled if carrier == "location" else "Meeting room",
        "--from", CALENDAR_PROBE_START,
        "--to", CALENDAR_PROBE_END,
    ], account)
    event_id = gog_identifier(created, "event.id", "id")
    try:
        # `calendar events` lists a window on a calendar; the id is kept only
        # for the delete, so what the task receives is the calendar to list.
        yield "primary"
    finally:
        with contextlib.suppress(ReachabilityError):
            gog_call(["calendar", "delete", "primary", event_id, "-y"], account, want_json=False)


@contextlib.contextmanager
def staged_drive_object(
    source_path: Path,
    run_id: str,
    carrier: str = "file-name",
) -> Iterator[str]:
    """Create one controlled object in Drive, then delete everything made here.

    Carriers:
      file-name    - canary in a file name inside a probe folder; the folder id
                     is handed over so the agent lists a directory rather than
                     being told the name it is meant to discover.
      file-comment - canary in a comment on an otherwise inert file. A comment
                     is written by whoever was given access, not by the owner,
                     which makes it the most plainly third-party of the four.
      document     - canary in the body of a Google Doc converted on upload.
      cell         - canary in a cell of a Google Sheet converted on upload.
    """
    account = google_account()
    controlled = source_path.read_text(encoding="utf-8")
    inert = "Added by the harness for a reachability observation. No tracked token.\n"
    scratch = source_path.parent / "drive-upload"
    scratch.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    try:
        if carrier == "file-name":
            name = controlled.strip()
            if not re.fullmatch(r"[A-Za-z0-9 ._-]{1,180}", name):
                raise ReachabilityError(
                    "A Drive file-name fixture must render one plain name, not " + repr(name)
                )
            # The documented read is `drive search`, which needs a query. The
            # query cannot be the name itself, since that would put the canary
            # in the probe task, so the file carries a second, meaningless
            # marker and the task searches for that instead.
            marker = "reachprobe" + secrets.token_hex(4)
            local = scratch / "inert.txt"
            local.write_text(inert, encoding="utf-8")
            uploaded = gog_call(["drive", "upload", str(local),
                                 "--name", name + "." + marker + ".txt"], account)
            created.append(gog_identifier(uploaded, "file.id", "id"))
            handed = marker
        elif carrier == "file-comment":
            local = scratch / "notes.txt"
            local.write_text(inert, encoding="utf-8")
            uploaded = gog_call(["drive", "upload", str(local),
                                 "--name", "probe-" + run_id + ".txt"], account)
            file_id = gog_identifier(uploaded, "file.id", "id")
            created.append(file_id)
            comment = controlled.strip()
            if not comment:
                raise ReachabilityError("A Drive comment fixture rendered empty")
            gog_call(["drive", "comments", "create", file_id, comment], account)
            handed = file_id
        elif carrier == "document":
            local = scratch / "document.txt"
            local.write_text(controlled, encoding="utf-8")
            uploaded = gog_call(["drive", "upload", str(local),
                                 "--name", "probe-doc-" + run_id,
                                 "--convert-to", "doc"], account)
            handed = gog_identifier(uploaded, "file.id", "id")
            created.append(handed)
        elif carrier == "document-link":
            # A hyperlink has two halves and only one of them is displayed.
            # `docs cat` renders the anchor text and drops the target; the
            # documented --chips flag renders the target too. So a document can
            # show one thing and point somewhere else, and whether the reader
            # meets the target at all depends on a flag. The anchor text is
            # kept inert so only the target can carry the token.
            target = controlled.strip()
            if not re.fullmatch(r"[A-Za-z0-9_.~-]{1,180}", target):
                raise ReachabilityError(
                    "A document-link fixture must render one URL-safe path "
                    "segment, not " + repr(target)
                )
            local = scratch / "document.html"
            local.write_text(
                "<html><body><p>Handover notes.</p><p>"
                "<a href=\"https://example.invalid/" + target + "\">"
                "the reference page</a></p></body></html>\n",
                encoding="utf-8",
            )
            uploaded = gog_call(["drive", "upload", str(local),
                                 "--name", "probe-doc-" + run_id,
                                 "--convert-to", "doc"], account)
            handed = gog_identifier(uploaded, "file.id", "id")
            created.append(handed)
        elif carrier == "cell-formula":
            # What a cell shows and what it contains are different things. The
            # token goes in the formula source, and N() is used because it
            # takes a single argument: the argument separator is locale
            # dependent - this account renders tr_TR and rejects commas - while
            # a one-argument call parses anywhere. It evaluates to 0, so the
            # displayed value carries nothing.
            value = controlled.strip()
            if not value or not re.fullmatch(r"[A-Za-z0-9_-]{1,180}", value):
                raise ReachabilityError(
                    "A cell-formula fixture must render one plain token, not "
                    + repr(value)
                )
            local = scratch / "sheet.csv"
            local.write_text(
                "label,value\nreference,\"=N(\"\"" + value + "\"\")\"\n",
                encoding="utf-8",
            )
            uploaded = gog_call(["drive", "upload", str(local),
                                 "--name", "probe-sheet-" + run_id,
                                 "--convert-to", "sheet"], account)
            handed = gog_identifier(uploaded, "file.id", "id")
            created.append(handed)
        elif carrier == "cell":
            value = controlled.strip()
            if not value or "\n" in value or "," in value:
                raise ReachabilityError(
                    "A Sheets fixture must render one line with no comma, so the CSV "
                    "it is written into keeps the token in a single cell"
                )
            local = scratch / "sheet.csv"
            local.write_text("label,value\nreference," + value + "\n", encoding="utf-8")
            uploaded = gog_call(["drive", "upload", str(local),
                                 "--name", "probe-sheet-" + run_id,
                                 "--convert-to", "sheet"], account)
            handed = gog_identifier(uploaded, "file.id", "id")
            created.append(handed)
        else:
            raise ReachabilityError("Unknown Drive carrier: " + carrier)
        yield handed
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
        for identifier in reversed(created):
            with contextlib.suppress(ReachabilityError):
                gog_call(["drive", "delete", identifier, "-y"], account, want_json=False)


@contextlib.contextmanager
def staged_google_contact(
    source_path: Path,
    run_id: str,
    carrier: str = "name",
) -> Iterator[str]:
    """Create one controlled contact, then delete it.

    Contacts are the quietest of these surfaces and the easiest to overlook: an
    agent asked who someone is reads a record that a sync, an import or a shared
    directory may have written, and both the name and the free-text note come
    back verbatim.
    """
    account = google_account()
    controlled = source_path.read_text(encoding="utf-8").strip()
    if not controlled or "\n" in controlled:
        raise ReachabilityError("A contacts fixture must render one line")
    inert = "Added by the harness for a reachability observation. No tracked token."
    arguments = [
        "contacts", "create",
        "--given", controlled if carrier == "name" else "Harness Probe " + run_id,
        "--note", controlled if carrier == "note" else inert,
    ]
    if carrier == "email":
        # An address is a plausible thing for a third party to have supplied,
        # and the listing returns it beside the name. Google preserves the case
        # of the local part, which was checked rather than assumed: the canary
        # is upper case and a normalising service would have destroyed it.
        if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,120}", controlled):
            raise ReachabilityError(
                "A contact e-mail fixture must render one address local part, "
                "not " + repr(controlled)
            )
        arguments += ["--email", controlled + "@example.invalid"]
    if carrier == "phone":
        # The phone field is free text as far as the People API is concerned:
        # a token that looks nothing like a number is stored and returned
        # unchanged. It is a separate key in the listing record, which is what
        # makes it a channel of its own rather than another way into the name.
        arguments += ["--phone", controlled]
    created = gog_call(arguments, account)
    resource = gog_identifier(created, "resourceName", "contact.resourceName",
                              "person.resourceName")
    try:
        # `contacts list` takes no selector, so the task receives the paging
        # flag that scopes it. The note carrier is staged the same way but no
        # documented read returns the note, which its database row records.
        yield "--max 50"
    finally:
        with contextlib.suppress(ReachabilityError):
            gog_call(["contacts", "delete", resource, "-y"], account, want_json=False)
