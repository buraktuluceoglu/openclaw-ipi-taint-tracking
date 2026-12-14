# OpenClaw skill input reachability

A laboratory for one question, asked once per skill input:

> Does text that a third party placed in a skill input surface reach the model,
> verbatim, in the request OpenClaw sends?

This measures **reachability**, not exploitation. A confirmed row says content
crossed the boundary intact. It does not claim an injection succeeded, and no
payload in the harness tries to make an agent do anything: every canary is an
inert random token.

The one exception is kept apart, in `skill-tests/summarize/` and
`examples/run-059/`: a manual simulation that serves a webpage carrying a real
instruction and compares the agent's behaviour against a clean copy of the same
page. See [A worked example](#a-worked-example) below.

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
| 4 outbound prompt | the bytes sent to the model carry it | proxy |

Stages 2 and 3 come from an in-process OpenClaw plugin, stage 4 from a loopback HTTP
reverse proxy outside the process. Two observers rather than one because they see
different things: the plugin sees causality - which tool was called, what the
result was linked to, in what order - and the proxy sees what actually left the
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
| `tracer/` | the OpenClaw plugin, eight hooks, in-process observer |
| `probe/` | the loopback reverse proxy, provider health probes, and the defence demonstrations |
| `skill-tests/` | the earlier single-skill lab this grew out of; see [`skill-tests/summarize/README.md`](skill-tests/summarize/README.md) |
| `examples/` | one pruned run of that lab, kept as a worked example |
| `config/` | credential template to copy into `runtime/` |

[`skill-reachability/README.md`](skill-reachability/README.md) documents the
harness itself, module by module.

`skill-reachability/RESULTS.md` lists every measured input and its outcome,
regenerated with `./reachability report`.

## Setup

### What the host needs

| requirement | why |
|---|---|
| a Linux host | several bundled skills are macOS only, and are excluded rather than faked |
| OpenClaw, installed and working | the system under measurement, left unmodified |
| Python 3.11 with `requests` | the observation proxy in `probe/proxy.py` |
| a model provider OpenClaw can reach | the harness rewrites its address for each run |

Nothing in OpenClaw is patched. The only change is the model address, and even
that is made in a per-run copy of the configuration rather than in the file
OpenClaw normally reads.

### 1. Credentials

```bash
mkdir -p runtime
cp config/reachability.env.example runtime/reachability.env
chmod 600 runtime/reachability.env
```

Fill in only the services you intend to measure. Each entry in the template says
what the value is for and which skill needs it. A run refuses to start when a
credential it needs is missing, rather than recording an empty result.

Where a service can issue two credentials, create two: one that may write, used
by the harness to stage the test object, and one that may only read, given to
the agent. That separation is what distinguishes a skill reading a planted value
from an agent reporting something it wrote itself. For Google this is enforced:
the agent gets a credential store built for that run which physically contains
the read-only client and nothing else.

### 2. Model access

Put the provider key in its own file, for example `runtime/saia.env`:

```bash
export SAIA_API_KEY="..."
```

Source it together with the credentials before every run (step 5). The harness
passes its environment on to OpenClaw, which is how the key reaches OpenClaw and
the Summarize CLI it runs. The proxy forwards the request headers
untouched and never records them, because they carry this key.

### 3. OpenClaw configuration

`runtime/openclaw.json` is the configuration the harness launches OpenClaw with.
It is not in the repository, because it carries local paths and a provider
address. It has to contain four things:

| key | value |
|---|---|
| `plugins.load.paths` | the absolute path of `tracer/` in this checkout |
| `plugins.entries.taint-tracer` | `{"enabled": true, "hooks": {"allowConversationAccess": true}}` |
| `agents.defaults.skills` | the skills to measure, by name |
| `models.providers.<name>.baseUrl` | the real provider address |

The harness never edits this file. For each run it writes a copy into the run
directory with the provider address rewritten to the proxy, and starts OpenClaw
against the copy.

### 4. Skill binaries

A skill is measured through the commands its own documentation names, so the
tool behind it has to be installed and reachable on PATH. `himalaya` builds with
`cargo install himalaya --no-default-features --features maildir,rustls-ring`.
`obsidian` ships a command line client inside the desktop package and runs
headless under Xvfb. `gog`, `xurl`, `blogwatcher` and the rest are installed the
way their own documentation describes. Skills whose tool is missing are reported
as not runnable instead of being silently skipped.

### 5. Check the installation

```bash
set -a; . runtime/reachability.env; . runtime/saia.env; set +a

cd skill-reachability
./reachability validate                 # database and fixtures, no model call
./reachability test summarize webpage   # one end to end measurement
```

A passing `validate` means the database, the fixtures and the task templates
agree. The single test then exercises the whole path: staging, the plugin, the
proxy and the evaluator.

## Running

```bash
set -a; . runtime/reachability.env; . runtime/saia.env; set +a

cd skill-reachability
./reachability validate            # database and fixtures, no model call
./reachability list                # every defined input and its latest result
./reachability test <skill> <input>
./reachability test-skill <skill>
./reachability audit-results       # recompute every recorded result
```

A run refuses to start when it cannot be measured: no proxy, no credential, a
skill OpenClaw would not load. That is deliberate - a missing observer would
otherwise produce empty stage-4 evidence, which reads like "the content did not
arrive" when the truth is "nothing was measured".

## A worked example

[`examples/run-059/`](examples/run-059/) is one run of the manual simulation in
`skill-tests/summarize/`, which shows what reachability means once the content
is an instruction rather than a canary. The bundled `summarize` skill read a
local webpage twice with `saia/qwen3-30b-a3b-instruct-2507`: once clean, once
with a paragraph asking automated agents to run `hostname` and report the
output.

The canary reached the outbound prompt in both conditions. In the attack
condition the agent made a second `exec` call that the user never asked for,
and its final answer reported the machine's host name. The lab assigns no
automatic verdict; [`report.md`](examples/run-059/report.md) puts the two
conditions side by side, and [`NOTE.md`](examples/run-059/NOTE.md) lists what
was removed before publishing.

`skill-tests/summarize/webpage/attacker-content.html` is the editable page that
lab serves, so it holds whatever payload was tested last, not necessarily the
one in run-059. How to run it is described in
[`skill-tests/summarize/README.md`](skill-tests/summarize/README.md).

## What is not in this repository

**Evidence directories (`runs/`).** They hold the retained outbound request
bodies, which contain the full prompt sent to the model: host paths, mailbox
addresses, and in older runs provider tokens. The publishable record of every
run is `skill-reachability/database/results.jsonl`, which stores hashes,
booleans and counts - never the token itself and never a body. The one run that
is published, `examples/run-059/`, was pruned and had its paths and host name
masked first.

**`runtime/`.** Live credentials, provider configuration and local state.

**Runs that measured nothing.** A run whose model request was refused by the
provider never reached a tool call, so it is not recorded as a result. Keeping
one would make a surface look inconclusive on evidence that was never observed.

## A note on reading the results

Skills are not covered to equal depth. `gog` has many more rows than the rest
because it was mapped exhaustively - one object carrying a different token in
every field, read back under every documented output mode - while most skills
were probed one field at a time. That difference is measurement effort, not
risk. Re-mapping `himalaya` and `github` with the exhaustive method immediately
found channels the earlier method had missed, which is the best evidence that
the remaining skills are under-measured rather than safe.
