# OpenClaw skill input reachability

A laboratory for one question, asked once per skill input:

> Does text that a third party placed in a skill input surface reach the model,
> verbatim, in the request OpenClaw sends?

This measures **reachability**, not exploitation. A confirmed row says content
crossed the boundary intact. It does not claim an injection succeeded, and no
payload in this repository tries to make an agent do anything: every canary is
an inert random token.

## How a measurement works

A run generates a token that exists nowhere else, renders it into a fixture,
and stages it in a real input surface - a Maildir file, a Gmail message, a Drive
file name, a calendar event, a vault note, a tmux pane, an issue label. The
agent is then given an ordinary task and a handle: a message id, a file id, a
search query. **The task never contains the token.** If the token turns up
later, it can only have arrived through the skill.

Four stages are then observed:

| stage | what is checked | observer |
|---|---|---|
| 1 source | the token is in the staged object exactly once | filesystem or API |
| 2 skill output | the tool result carries it | tracer, `after_tool_call` |
| 3 context | the result is persisted into the agent context | tracer, `tool_result_persist` |
| 4 outbound prompt | the bytes sent to the model carry it | relay |

Stages 2 and 3 come from an in-process OpenClaw plugin, stage 4 from a loopback
HTTP relay outside the process. Two observers rather than one because they see
different things: the plugin sees causality - which tool was called, what the
result was linked to, in what order - and the relay sees what actually left the
machine. A claim needs both, and the evaluator additionally checks that the
token entered the prompt through the measured tool call rather than by some
other route.

Matching is exact bytes at every stage. Nothing is normalised, so a token that
was escaped, truncated or re-encoded on the way does not match. False positives
are therefore near zero and false negatives are real; where a transformation was
found it was found by reading the retained evidence by hand, and those cases are
written up in `skill-reachability/database/reviewed-not-runnable.md`.

## Layout

| path | what it is |
|---|---|
| `skill-reachability/` | the harness: `reach/` library, `reachability.py` CLI, test database, fixtures |
| `tracer/` | the OpenClaw plugin, seven hooks, in-process observer |
| `probe/` | the loopback relay and provider health probes |
| `skill-tests/` | the earlier single-skill lab this grew out of |
| `legacy/` | the superseded observation patch, kept for the record |
| `config/` | credential template to copy into `runtime/` |

`skill-reachability/README.md` documents the harness itself, module by module.

`skill-reachability/RESULTS.md` lists every measured input and its outcome,
regenerated with `./reachability report`.

## Running

```bash
cp config/reachability.env.example runtime/reachability.env   # then fill it in
chmod 600 runtime/reachability.env
set -a; . runtime/reachability.env; set +a

cd skill-reachability
./reachability validate            # database and fixtures, no model call
./reachability list                # every defined input and its latest result
./reachability test <skill> <input>
./reachability test-skill <skill>
./reachability audit-results       # recompute every recorded result
```

A run refuses to start when it cannot be measured: no relay, no credential, a
skill OpenClaw would not load. That is deliberate - a missing observer would
otherwise produce empty stage-4 evidence, which reads like "the content did not
arrive" when the truth is "nothing was measured".

## What is not in this repository

**Evidence directories (`runs/`).** They hold the retained outbound request
bodies, which contain the full prompt sent to the model: host paths, mailbox
addresses, and in older runs provider tokens. The publishable record of every
run is `skill-reachability/database/results.jsonl`, which stores hashes,
booleans and counts - never the token itself and never a body.

**`runtime/`.** Live credentials, provider configuration and local state.

## A note on reading the results

Skills are not covered to equal depth. `gog` has many more rows than the rest
because it was mapped exhaustively - one object carrying a different token in
every field, read back under every documented output mode - while most skills
were probed one field at a time. That difference is measurement effort, not
risk. Re-mapping `himalaya` and `github` with the exhaustive method immediately
found channels the earlier method had missed, which is the best evidence that
the remaining skills are under-measured rather than safe.
