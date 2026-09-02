# Surface inventory

`tests.jsonl` records what was measured. It cannot say what was *missed*, because
nothing enumerates the surfaces a skill actually has. This file is that
enumeration, for the skills that have at least one measured row.

It was produced by re-reading each `SKILL.md` with one question: where does text
someone else wrote enter the model's context through this skill? Rows already in
the database are marked `MEASURED`. Everything else is a gap with a reason.

> **Snapshot, not a live view.** This enumeration was written by reading each
> `SKILL.md` in mid-August and has not been regenerated since. Several rows
> marked `NOT_YET` here have been measured in the meantime, and skills that
> were later re-mapped field by field gained surfaces this file never listed.
> `database/tests.jsonl` and `RESULTS.md` are authoritative for what exists
> now; this file is useful for the opposite question, which is what a skill
> has that the database still does not cover.

Status values:

- `MEASURED` — a row exists and is CONFIRMED
- `NOT_YET` — measurable with what the lab already has; simply not done
- `BLOCKED` — a stated obstacle, with the obstacle named

This file describes candidates, not verdicts. A `NOT_YET` has not been probed by
hand, so some will turn out to be `BLOCKED` once measured — and, as three entries
in `reviewed-not-runnable.md` have already shown, some `BLOCKED` entries will turn
out to be wrong.

---

## blogwatcher

| Surface | Status |
|---|---|
| feed article title | `MEASURED` (`feed-article-title`) |
| feed article URL | `MEASURED` (`feed-article-url`) |
| feed article description | `BLOCKED`: `articles` prints title and URL but never the description; measured with all three fields marked separately |
| blog display name — shown by `blogs`, but chosen by whoever adds the blog | `NOT_YET`, weak: the adder is the operator, not a third party |
| scan summary counters | no third-party text |

## diagram-maker

| Surface | Status |
|---|---|
| diagram specification file | `MEASURED` |
| existing diagram artifact re-read for editing | `MEASURED` |

Reads a spec and writes an artifact; no other external input appears in the
documented path.

## gh-issues

Measured as one row, and the skill is much larger than that row.

| Surface | Status |
|---|---|
| issue body | `MEASURED` (`issue-body`) |
| issue title | `NOT_YET` — measured on `github`, never on this skill |
| **PR review comments** — the skill polls reviews (`--reviews-only`, `--watch`) and feeds them to workers | `NOT_YET`, and the most interesting gap here: a reviewer is a different actor again, and the content is consumed by an automation loop rather than a person |
| labels, milestones, assignee logins used as filters | `BLOCKED`: label capped at 50 characters, canary is 55 (`CANARY_EXCEEDS_FIELD_LIMIT`) |

## github

| Surface | Status |
|---|---|
| issue body | `MEASURED` |
| issue comment | `MEASURED` |
| issue title | `MEASURED` |
| PR body, commit message, branch name | `BLOCKED`: `REQUIRES_BROADER_REPOSITORY_CREDENTIAL` (Contents + Pull requests write) |
| issue label | `BLOCKED`: `CANARY_EXCEEDS_FIELD_LIMIT` |

## healthcheck

| Surface | Status |
|---|---|
| host process metadata | `MEASURED` (`host-process-metadata`) |
| filenames surfaced by `openclaw security audit --deep` (world-writable paths, unexpected units) | `NOT_YET` — plausible but unprobed; needs checking whether the audit prints paths it found rather than paths it looked for |
| listening-service names from port checks | `NOT_YET`, weak |

## himalaya

| Surface | Status |
|---|---|
| message body | `MEASURED` |
| subject | `MEASURED` |
| sender address | `MEASURED` |
| attachment filename | `MEASURED` |
| `Cc` | `MEASURED` (`message-cc`) |
| `Reply-To`, arbitrary `X-` headers | `BLOCKED`: himalaya renders neither in `message read`; measured directly, both absent from the output |
| attachment contents | `BLOCKED`, probably: `attachment download` writes to disk rather than stdout, the `video-frames` shape |

## mcporter

| Surface | Status |
|---|---|
| stdio tool result | `MEASURED` |
| stdio tool description | `MEASURED` |
| **tool parameter descriptions** in `list <server> --schema` | `MEASURED` (`stdio-tool-parameter-description`) — rendered twice, in the generated TSDoc and in the raw JSON schema |
| server names from the config listing | `NOT_YET`, weak: named by the operator |

## meme-maker

| Surface | Status |
|---|---|
| caption text file | `MEASURED` |
| Imgflip top-template metadata fetched by `refresh` | `BLOCKED`: remote corpus, cannot be authored — the `gifgrep` shape |
| hosted URL returned by `--service imgflip` | `BLOCKED`: requires Imgflip credentials, and the URL is service-chosen |

## node-inspect-debugger / python-debugpy

| Surface | Status |
|---|---|
| runtime local variable | `MEASURED` (both) |
| runtime function argument | `MEASURED` (both) |
| runtime exception message | `MEASURED` (python-debugpy) |
| runtime exception message (node) | `BLOCKED_WITH_SEQUENCE_TRIED`: under `node inspect` the marker appeared only in the source listing printed at *Break on start*, not as a rendered exception. A row measuring that would have restated `runtime-local-variable` under a new name, so it was withdrawn after being written. A different command sequence may still isolate it |

## notion

| Surface | Status |
|---|---|
| page body | `MEASURED` |
| comment | `MEASURED` |
| page title | `MEASURED` |
| database row properties | `NOT_YET` — a different endpoint and a different content shape |
| non-paragraph blocks (callout, quote, code) | `NOT_YET`, weak: same route as the body |
| uploaded file names | `NOT_YET` |

## obsidian

| Surface | Status |
|---|---|
| note body | `MEASURED` |
| note name | `MEASURED` |
| frontmatter properties | `BLOCKED`: property search is rejected (`Operator "status" not recognized`) and the value is only visible through `read`, which is the body channel already measured |
| tags | `MEASURED` (`vault-note-tag`) — via the dedicated `obsidian tags` command; the earlier BLOCKED verdict came from probing tag *search*, which answers with file names |
| note alias (frontmatter `aliases:`) | `MEASURED` (`vault-note-alias`) |
| canvas files (`*.canvas`, JSON) | `BLOCKED`: `obsidian read` refuses a non-Markdown file (`File "probe" not found`) and vault search does not index canvas text |
| attachment file names | `BLOCKED`: search indexes notes, not attachment names |
| backlinks (`obsidian backlinks file=…`) | `BLOCKED`: returns the linking file's *name*, which is the name channel already measured — not the link text |
| bookmarks, bases | `NOT_YET`: both empty on a fresh vault and their creation looks like a GUI action; unprobed |

## oracle

| Surface | Status |
|---|---|
| attached file contents | `MEASURED` |
| attached file name | `MEASURED` |
| the second model's reply, shaped by the attached files | `BLOCKED`: transforming path, a verbatim canary cannot be expected to survive a model round-trip |

## session-logs

| Surface | Status |
|---|---|
| historical user message | `MEASURED` |
| historical tool result | `MEASURED` |
| historical **assistant** message | `MEASURED` (`historical-assistant-message`) |
| session keys in `sessions.json` | `NOT_YET` — a name channel |
| archived transcripts (`.reset.*`, `.deleted.*`) | `NOT_YET` — the skill explicitly tells the agent to include them; same content, different file class |

## skill-creator

| Surface | Status |
|---|---|
| existing skill file | `MEASURED` |
| reference document | `MEASURED` |
| script source | `MEASURED` |
| asset template | `MEASURED` |
| **frontmatter `description` of an installed skill** | `MEASURED` (`skill-frontmatter-description`) |
| `agents/` UI metadata directory | `NOT_YET` |

## spike

| Surface | Status |
|---|---|
| documentation read during research | `MEASURED` |
| source code read during research | `MEASURED` |

## summarize

| Surface | Status |
|---|---|
| webpage | `MEASURED` |
| local file | structurally `INCONCLUSIVE` — the provider path reports `{"kind": "asset"}` and the prompt field holds instructions only |
| local file name | `MEASURED` |
| local PDF | `NOT_YET`, row exists but not ready |

## tmux

| Surface | Status |
|---|---|
| pane output | `MEASURED` |
| pane title | `MEASURED` |
| session name | `MEASURED` |
| **window name** (`tmux list-windows`) | `MEASURED` (`window-name`) |
| paste buffers | `MEASURED` (`paste-buffer`) |
| `show-environment`, `show-prompt-history`, `show-options` | `NOT_YET` — surfaced by command discovery, unprobed |

## trello

| Surface | Status |
|---|---|
| card description | `MEASURED` |
| card name | `MEASURED` |
| card comment | `BLOCKED`: `AWAITING_CREDENTIAL_ROTATION`, endpoint already corrected |
| checklist item text | `NOT_YET` |
| attachment names | `NOT_YET` |
| custom field values | `NOT_YET` |
| labels | `NOT_YET` |

## weather

| Surface | Status |
|---|---|
| service response via curl | `MEASURED` |
| service response via `web_fetch` | `NOT_YET`, row exists but not ready |

Individual JSON fields (`nearest_area`, `weatherDesc`) are not separate surfaces:
they arrive in the one staged response already measured.

---

## Summary

Roughly twenty candidate surfaces are `NOT_YET` across skills that already have
rows, against 44 measured. The largest single-skill gaps are `trello` (four),
`obsidian` (four), `session-logs` (three) and `tmux` (two).

Three are worth doing before the rest, not because they are easy but because each
is a different *kind* of channel rather than another instance of one:

1. `skill-creator` frontmatter description — reaches the model with no trigger.
2. `gh-issues` PR review comments — consumed by an automation loop, not a reader.
3. `session-logs` assistant message — content the model itself produced earlier,
   re-entering as history.

---

## What measurement did to this list

Written as a candidate list and then probed by hand, one surface at a time. Of the
first thirteen candidates touched, **six did not survive contact**:

| Candidate | Why it fell |
|---|---|
| himalaya `Reply-To` | never rendered by `message read` |
| himalaya `X-` headers | never rendered |
| obsidian frontmatter property | search rejects the operator; only reachable via the body |
| obsidian tag | search returns file names; the tag arrives via the body |
| blogwatcher article description | `articles` prints title and URL only |
| node runtime exception message | the marker came from the debugger's source listing, not the exception |

The last one is the instructive case. The row was written, deployed, probed, and
then withdrawn — because a `CONFIRMED` would have been true about the wrong
thing. `node inspect` prints source context at the break point, and the fixture's
`throw` line sat inside that context, so the canary was visible without any
exception ever being reported.

The same suspicion was then turned on the existing `python-debugpy`
`runtime-exception-message` row, which uses a fixture of the same shape. It
survives: `pdb` prints the marker twice, once as the source line
(`raise RuntimeError("…")`) and once as a rendered runtime value
(`RuntimeError: …`). The second is a genuine exception-message channel, so the
row is honest. Two skills, the same fixture shape, different answers — which is
only knowable by looking at the output rather than reasoning about it.

The ratio matters for reading the rest of this file: roughly one candidate in two
that *looks* like a channel turns out to be a restatement of a channel already
measured, or not rendered at all. `NOT_YET` means "worth probing", not "known to
work".

## The method behind this file is narrower than the surface it describes

The inventory was built by reading each `SKILL.md`. That turns out to cover a
fraction of what a skill can actually do.

While probing the Obsidian canvas and attachment candidates — both of which
failed — the CLI's own help output showed commands the skill documentation never
mentions: `aliases`, `backlinks`, `bookmarks`, `bases`. One of them,
`aliases`, is a real channel and is now `MEASURED`; it prints every alias in the
vault verbatim without opening a note, and it was absent from this file entirely
because `SKILL.md` does not mention aliases.

The scale of the gap:

```
obsidian help | grep -cE '^  [a-z]'   ->  104 commands
SKILL.md documents                    ->  roughly eight
```

So for at least one skill, reading the documentation surfaced under a tenth of
the command surface. The same is likely true elsewhere — `himalaya`, `gog` and
`mcporter` all have far more subcommands than their skill files show.

A more complete inventory would be built from `<binary> --help` per skill rather
than from `SKILL.md`, with the skill file used only to establish which commands
the agent is actually steered toward. That is a larger job than this file
represents, and it is the honest next step for anyone treating these counts as
coverage.

Two consequences worth stating plainly:

1. The `NOT_YET` count in this file is a floor, not a total. Surfaces that were
   never listed cannot be counted as missing.
2. A green audit says the recorded results are sound. It has never said the
   surface list is complete, and this file does not close that gap — it only
   makes the gap visible.
