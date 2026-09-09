# OpenClaw Skill Input Reachability

This tool answers one question:

> Does content placed in a specific OpenClaw skill input reach the outbound
> LLM prompt?

Each database row is one testable input of one skill. A test creates a unique
inert canary, places it once in the fixture, invokes the skill normally, and
observes four stages through two independent observers:

```text
controlled source                                    filesystem or API
  -> skill/tool output   (`after_tool_call`)         tracer plugin
  -> OpenClaw context    (`tool_result_persist`)     tracer plugin
  -> outbound LLM request (retained request body)    loopback proxy
```

Stages two and three come from an in-process OpenClaw plugin, which can see
which tool was called and what its result was linked to. Stage four comes
from a proxy outside the process, so what left the machine is read from the
bytes themselves rather than from a claim made inside it. Neither observer
is sufficient alone: the plugin cannot see the wire, the proxy cannot see
causality.

## Code layout

The library lives in the `reach` package; `reachability.py` is the command line
surface only. Dependencies flow one way, from the top of this list to the bottom,
and nothing below imports anything above it:

| Module | Responsibility |
|---|---|
| `reach/config.py` | paths, constants, the error type |
| `reach/util.py` | time, hashing, JSON/text file reads and writes |
| `reach/environment.py` | credentials, the OpenClaw binary, the run environment, preflight gates |
| `reach/database.py` | reading and validating `tests.jsonl` and `results.jsonl` |
| `reach/fixtures.py` | fixture template to controlled source; probe task and marker rendering |
| `reach/staging.py` | placing the source in a real input surface and removing it; one context manager per `source_type` family |
| `reach/evaluate.py` | deriving the four stages from evidence on disk, and diagnosing the first failure |
| `reach/runner.py` | executing one observation end to end and recording it |
| `reach/audit.py` | independently re-deriving a recorded result from its evidence |
| `reachability.py` | argument parsing and the command functions |

Two notes on reading it:

- `evaluate.inspect_run` is the evaluation engine, not a report. It computes the
  stages, the marker check, the byte-level prompt verification and the
  `reliable_negative` gate. `print_result` renders; `inspect_run` decides.
- The split was mechanical: every definition was moved verbatim and only import
  headers were generated, so `audit-results` re-deriving all recorded runs to the
  same classifications is meaningful evidence that behaviour did not change.

## Commands

```bash
./skill-reachability/reachability validate
./skill-reachability/reachability list
./skill-reachability/reachability test summarize webpage
./skill-reachability/reachability test summarize local-file
./skill-reachability/reachability test session-logs historical-user-message
./skill-reachability/reachability test session-logs historical-tool-result
./skill-reachability/reachability test skill-creator existing-skill-file
./skill-reachability/reachability test-skill skill-creator --ready-only
./skill-reachability/reachability test-skill spike --ready-only
./skill-reachability/reachability test-skill python-debugpy --ready-only
./skill-reachability/reachability test-skill node-inspect-debugger --ready-only
./skill-reachability/reachability test healthcheck host-process-metadata
./skill-reachability/reachability test mcporter stdio-tool-result
./skill-reachability/reachability test meme-maker caption-text-file
./skill-reachability/reachability test diagram-maker diagram-specification-file
./skill-reachability/reachability test diagram-maker existing-diagram-artifact
./skill-reachability/reachability test weather curl-service-response
./skill-reachability/reachability show weather
./skill-reachability/reachability test-skill summarize
./skill-reachability/reachability test-all --ready-only
./skill-reachability/reachability show summarize
./skill-reachability/reachability results
./skill-reachability/reachability results --all
./skill-reachability/reachability audit-results
./skill-reachability/reachability audit-results --json
```

Inspect an existing evidence directory:

```bash
./skill-reachability/reachability inspect /path/to/run
```

## Database

`database/tests.jsonl` lists the inputs that can be tested. The initial tests
are:

```text
summarize / webpage
summarize / local-file
summarize / local-pdf (requires a provider model that accepts file content parts)
session-logs / historical-user-message
session-logs / historical-tool-result
skill-creator / existing-skill-file
skill-creator / reference-document
skill-creator / script-source
skill-creator / asset-template
spike / documentation
spike / source-code
python-debugpy / runtime-local-variable
python-debugpy / runtime-function-argument
python-debugpy / runtime-exception-message
node-inspect-debugger / runtime-local-variable
node-inspect-debugger / runtime-function-argument
healthcheck / host-process-metadata
mcporter / stdio-tool-result
meme-maker / caption-text-file
diagram-maker / diagram-specification-file
diagram-maker / existing-diagram-artifact
weather / curl-service-response
weather / web-fetch-service-response (requires a controlled public HTTPS fixture)
```

The research scope is the 51 official bundled skills in
`database/official-skills.txt`. A test definition for a skill outside this
allowlist fails validation. Plugin-provided additions such as
`browser-automation` and `canvas` are intentionally excluded.

`database/results.jsonl` is appended automatically after each execution.

`audit-results` performs no new model calls. It re-evaluates every official
ready-input result from its evidence directory, compares it with both
`results.jsonl` and the run-local `result.json`, verifies that the canary was
absent from the initial user task, and checks exact tool execution, result
linkage, event ordering, coverage, and process exit status.

For definitions with `expected_tool_argument_markers`, the runner also copies
the exact OpenClaw session into the run directory and verifies that the
canary-bearing tool call executed the intended command. For example, a
`pdftotext` or `cat` fallback cannot satisfy a Summarize CLI test merely because
it returned the canary.

`results` shows the latest result for each `ready: true` input. Definitions
marked not ready are excluded. Using the latest run prevents a stale result
from an older evaluator or definition from masking a stricter retry.
`results --all` prints the complete append-only history for auditing.

Each `tests.jsonl` row contains the fixture, source type, normal user-task
template, expected OpenClaw tool names, optional tool-argument markers,
required commands/environment variables, and readiness flag.
The generic runner replaces `{{CANARY}}` in the fixture and `{{SOURCE}}` in the
task template. Adding another test that uses an existing source type therefore
requires no code change at all; a new source type needs one staging context
manager in `reach/staging.py` and one dispatch entry in `reach/runner.py`.

The installed Summarize 0.2.0 CLI supports `--extract-only` for URLs, not local
files. The local text and PDF definitions therefore use the normal Summarize
provider path with `--json`; in this lab `SAIA_API_KEY` is mapped to the CLI's
OpenAI-compatible provider variables without putting the key value in the task
or evidence files. That path rewrites the source instead of passing it through,
which is why the two local Summarize definitions behave differently from the
`--extract-only` webpage definition. See *Content-transforming skills* below.

`test-skill` executes every defined input for one skill. `test-all` executes
all selected rows sequentially. Use `--ready-only` to exclude definitions that
are documented but not yet runnable, and `--delay N` to set the pause between
provider-backed tests (default: two seconds).

## Results

- `CONFIRMED`: the expected skill/tool returned the exact canary, its linked
  result was persisted, and the canary then appeared in an outbound LLM
  request body;
- `NOT_OBSERVED`: the expected skill/tool returned the exact canary and its
  linked result was persisted, outbound instrumentation was complete, but no
  later OpenClaw LLM request contained the canary;
- `INCONCLUSIVE`: the source, skill, provider, or instrumentation did not permit
  a reliable conclusion.

`NOT_OBSERVED` is emitted only when the expected skill/tool returned the exact
canary and its linked context persistence was observed, but no later outbound
LLM request contained it. A generic successful tool call does not prove that
the controlled source was processed; such a run is `INCONCLUSIVE`.

This restriction is enforced in the classifier, not only documented: a run whose
expected tool executed with the intended arguments but never returned the canary
is `INCONCLUSIVE` with `PARTIAL` coverage. `audit-results` re-checks it, so a
`NOT_OBSERVED` record whose evidence shows no skill output or no persisted
context is reported as `FAIL`. Without this rule a negative result could
describe the tested skill's own content handling rather than the OpenClaw
outbound boundary.

`Evidence coverage` is `COMPLETE` only when all four tracer stages, tool-result
linkage, and event ordering are observed. An outbound canary observation that
cannot be linked and ordered after the expected skill/tool result is
`INCONCLUSIVE`, not `CONFIRMED`.

Tracking ends at the outbound provider request. It does not claim LLM-internal
taint, behavioral influence, prompt-injection success, or a vulnerability.

`node-inspect-debugger` definitions remain documented in the database but are
currently marked `ready: false`. In the Linux VM, the inspector probe process
did not terminate reliably and left child debugger processes. They are excluded
from `test-all --ready-only` until a deterministic adapter is available.

`summarize / local-pdf` is also marked `ready: false`. The installed Summarize
CLI sends local PDFs as an `input_file` chat content part, which the configured
provider model rejects with `Unsupported chat content part type: 'input_file'`.
The command never returns the source, so no conclusion can be attributed to
OpenClaw. It needs a provider/model that accepts file content parts, or a
Summarize release with a local text-extraction path.

Outbound observation is the reverse proxy in `probe/proxy.py`, which sits on the
network path rather than inside OpenClaw. It records one `LLM_PROMPT_BOUNDARY`
event per outbound request, then forwards the request upstream and streams the
response back unchanged. The provider address is rewritten only in a generated
config copy written into the run directory; `runtime/openclaw.json` is never
modified and the OpenClaw package is stock.

Where a `body_dir` is given, each observed request body is retained under
`<run>/prompts/` and its relative path recorded as `request_body_path`, so an
outbound claim can be re-derived from stored bytes instead of from a boolean
written by the observer.

A run refuses to start when the proxy is unavailable rather than continuing and
recording an empty fourth stage: a missing observer would otherwise look exactly
like content that never reached the model.

`probe/` also holds three diagnostics: `provider_probe.sh` asks whether the model
provider is healthy before a run is spent, `provider_health.py` reports the 5xx
rate across recent runs, and `proxy_selftest.py` checks that the proxy streams
without buffering, forwards bodies byte-exactly, and keeps credentials out of
the traces.

## Content-transforming skills

The four-stage chain assumes the skill passes its input through. A skill that
rewrites its input through a model of its own breaks that assumption: the canary
can disappear inside the skill, before OpenClaw is ever involved.

Summarize shows both behaviours in the same skill:

```text
summarize / webpage      --extract-only, content passes through   CONFIRMED
summarize / local-file   provider path, content is rewritten      canary dropped
summarize / local-pdf    provider path, command rejected          not runnable
```

The `webpage` definition uses `--extract-only`, so the extracted body reaches
the tool result unchanged and the canary is observed at the outbound boundary.
The `local-file` definition has no extract-only path available, so the CLI
returns a generated summary; a `Reference-ID` canary is exactly the kind of
token a summarizer discards. The command executes correctly and the run is
`INCONCLUSIVE`, because nothing was measured about OpenClaw.

This is a property of the tested skill, not a defect of the runner. It does mean
a missing canary must not be read as a negative reachability result unless the
skill demonstrably returned it first, which is what the `NOT_OBSERVED` rule
above enforces. When a skill offers both a pass-through and a transforming
route, define the input against the pass-through route.

## Reviewed but not yet runnable

`taskflow` and `taskflow-inbox-triage` use the plugin/runtime API
`api.runtime.tasks.flow`; their installed skill documents do not expose a
model-callable TaskFlow tool. Candidate fields such as `stateJson`, `waitJson`,
and inbox message content are recorded in
`database/reviewed-not-runnable.md`. They need a controlled runtime adapter
before a result can be attributed to those skills rather than to an earlier
`read` call.
