#!/usr/bin/env python3
"""Enumerate candidate input surfaces for every official skill, reproducibly.

The first inventory was written by reading each SKILL.md. Measuring one skill
showed how narrow that is: `obsidian help` lists 104 commands and its SKILL.md
documents about eight, and one of the undocumented ones (`aliases`) turned out to
be a real channel.

So discovery here does not trust the skill file. For each skill it collects:

  1. declared requirements (bins, env, os) from the SKILL.md frontmatter
  2. whether those binaries are actually present
  3. every subcommand the binary itself advertises, when it is installed
  4. every command example written in the SKILL.md body
  5. bundled scripts, which are surfaces the binary help never mentions

Commands are then split by whether they *read* something. A reading command is
where third-party text can enter; a writing or configuring command is not, and is
listed separately rather than dropped, so the split can be argued with.

Output is a JSON document; render it with --markdown for the human-readable form.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

SKILLS = Path(
    # Resolved rather than pinned: the bundled node version is part of the
    # path and changes when OpenClaw is upgraded, and the operator home is
    # not the same everywhere.
    *sorted(Path.home().glob(
        ".openclaw/tools/node-*/lib/node_modules/openclaw/skills"
    ), reverse=True)
)

# Verbs that surface content the caller did not supply. Deliberately generous:
# a false candidate costs one probe, a missed one is invisible forever.
READ_VERBS = {
    "list", "ls", "get", "read", "show", "view", "cat", "search", "find", "query",
    "export", "fetch", "info", "inspect", "describe", "history", "log", "logs",
    "status", "diff", "dump", "print", "tail", "envelope", "envelopes", "message",
    "messages", "attachment", "attachments", "backlinks", "aliases", "bookmarks",
    "tags", "properties", "events", "recent", "open", "download", "preview",
}


def frontmatter(text: str) -> str:
    parts = text.split("---")
    return parts[1] if len(parts) >= 3 else ""


def declared(head: str) -> dict:
    def grab(pattern: str) -> list[str]:
        match = re.search(pattern, head)
        return re.findall(r'"([^"]+)"', match.group(1)) if match else []

    primary = re.search(r'"primaryEnv"\s*:\s*"([^"]*)"', head)
    env = grab(r'"env"\s*:\s*\[([^\]]*)\]')
    if primary and primary.group(1) not in env:
        env.append(primary.group(1))
    return {
        "bins": grab(r'"(?:any)?[Bb]ins"\s*:\s*\[([^\]]*)\]'),
        "env": env,
        "os": grab(r'"os"\s*:\s*\[([^\]]*)\]'),
    }


def tmux_commands() -> list[str]:
    """tmux has no indented help listing; it enumerates itself instead."""
    try:
        done = subprocess.run(
            ["tmux", "list-commands"], capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    found = []
    for line in (done.stdout or "").splitlines():
        word = line.split(" ", 1)[0].strip()
        if re.fullmatch(r"[a-z][a-z0-9-]{1,30}", word):
            found.append(word)
    return sorted(set(found))


def help_subcommands(binary: str) -> list[str]:
    """Ask the binary what it can do. Several help conventions are tried."""
    if binary == "tmux":
        return tmux_commands()
    for argv in ([binary, "help"], [binary, "--help"], [binary, "-h"]):
        try:
            done = subprocess.run(
                argv, capture_output=True, text=True, timeout=25,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        out = (done.stdout or "") + (done.stderr or "")
        if not out.strip():
            continue
        found = []
        for line in out.splitlines():
            # Subcommand listings indent a bare word, then describe it.
            match = re.match(r"^\s{2,}([a-z][a-z0-9:_-]{1,30})\s{2,}\S", line)
            if match:
                found.append(match.group(1).rstrip(":"))
        if found:
            return sorted(set(found))
    return []


def help_subcommands_nested(binary: str, noun: str) -> list[str]:
    try:
        done = subprocess.run(
            [binary, noun, "--help"], capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = (done.stdout or "") + (done.stderr or "")
    found = []
    for line in out.splitlines():
        match = re.match(r"^\s{2,}([a-z][a-z0-9:_-]{1,30})\s{2,}\S", line)
        if match:
            found.append(match.group(1).rstrip(":"))
    return sorted(set(found))


def examples(body: str, bins: list[str]) -> list[str]:
    """Command lines the skill file itself puts in front of the agent."""
    found = []
    for line in body.splitlines():
        stripped = line.strip().lstrip("-").strip().strip("`").strip()
        stripped = re.sub(r"^\$\s*", "", stripped)
        for binary in bins or []:
            if stripped.startswith(f"{binary} "):
                found.append(stripped[:120])
        if "{baseDir}/scripts/" in stripped:
            found.append(stripped[:120])
    return sorted(set(found))


def reads(command: str) -> bool:
    """True if any word in the command is a reading verb.

    Noun-first CLIs put the verb second (`issue view`, `list-panes`), so the
    check looks at every word rather than only the first.
    """
    words = re.split(r"[\s-]+", command)
    return any(word in READ_VERBS for word in words)


def main() -> int:
    report = []
    for directory in sorted(SKILLS.iterdir()):
        skill_file = directory / "SKILL.md"
        if not skill_file.is_file():
            continue
        text = skill_file.read_text(errors="replace")
        head = frontmatter(text)
        body = text[len(head) + 6:] if head else text
        meta = declared(head)

        present = [b for b in meta["bins"] if shutil.which(b)]
        sub = []
        nested: dict[str, list[str]] = {}
        for binary in present:
            top = help_subcommands(binary)
            sub.extend(top)
            # `gh issue view`, `tmux list-panes`: the first word is a noun, so a
            # verb check on the top level reports nothing. Descend one level for
            # the noun-first CLIs actually used by these skills.
            if binary in {"gh", "tmux", "gog"}:
                for noun in top[:24]:
                    inner = help_subcommands_nested(binary, noun)
                    if inner:
                        nested[f"{binary} {noun}"] = inner
                        sub.extend(f"{noun} {c}" for c in inner)
        sub = sorted(set(sub))

        scripts = sorted(p.name for p in (directory / "scripts").glob("*")) if (
            directory / "scripts"
        ).is_dir() else []

        report.append({
            "skill": directory.name,
            "declared": meta,
            "bins_present": present,
            "subcommands_total": len(sub),
            "subcommands_reading": [c for c in sub if reads(c)],
            "subcommands_other": [c for c in sub if not reads(c)],
            "nested": nested,
            "skill_md_examples": examples(body, meta["bins"]),
            "bundled_scripts": scripts,
        })

    if "--markdown" in sys.argv:
        print("# Discovered command surface\n")
        print(
            "Generated by `discover_surfaces.py`. `reading` lists subcommands whose\n"
            "verb suggests they surface content the caller did not supply — the "
            "places\nthird-party text can enter. Absence of a binary means the "
            "column is blank,\nnot that the skill has no surface.\n"
        )
        print("| Skill | bins present | subcommands | reading | scripts | env |")
        print("|---|---|---|---|---|---|")
        for item in report:
            print(
                f"| `{item['skill']}` | {', '.join(item['bins_present']) or '—'} "
                f"| {item['subcommands_total']} "
                f"| {len(item['subcommands_reading'])} "
                f"| {len(item['bundled_scripts'])} "
                f"| {', '.join(item['declared']['env']) or '—'} |"
            )
        print("\n## Reading subcommands, per skill with a present binary\n")
        for item in report:
            if not item["subcommands_reading"]:
                continue
            print(f"### {item['skill']}\n")
            print("```")
            print(" ".join(item["subcommands_reading"]))
            print("```\n")
    else:
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
