# probe/

Observation and diagnostic tooling for the summarize IPI harness.

## Production code

| File | Role |
|---|---|
| `relay.py` | Loopback observation relay, shared by both harnesses. Started per run by `run.py`'s `relay_environment()` and by `reach/environment.py`'s `relay_environment()`; records one `LLM_PROMPT_BOUNDARY` event per outbound model request into `relay-prompt-trace.jsonl`, then forwards the request upstream and streams the response back unchanged. On by default; `LAB_RELAY=0` disables it. |

When a `body_dir` is given, each observed request body is also retained under
`<run>/prompts/` and its relative path recorded as `request_body_path`, so an
outbound claim can be re-derived from stored bytes instead of a boolean written
by the observer. skill-reachability depends on this; the summarize harness does
not use it.

The relay rewrites the provider `baseUrl` only in a generated config copy
(`openclaw.relay.json`, written into the condition directory). `runtime/openclaw.json`
is never modified, and the OpenClaw package is stock.

## Diagnostics

| File | Answers |
|---|---|
| `provider_probe.sh` | Is the model provider healthy right now? Run before spending a lab run. Needs `SAIA_API_KEY`. |
| `provider_health.py` | What was the 5xx rate across recent runs, broken down by observer? |
| `relay_selftest.py` | Does the relay stream SSE without buffering, forward bodies byte-exactly, and keep credentials out of traces? |

## History

Before 2026-08-23 the prompt boundary was observed by a patch injected into the
OpenClaw distribution (`../patch_prompt_boundary.py`). That patch is uninstalled and
the distribution is back to its original bytes; the script and its metadata
(`../runtime/openclaw-prompt-patch.json`) are retained only to document how earlier
runs were measured. The summarize harness switched first; skill-reachability
followed on 2026-08-26, verified by evaluating all 103 stored runs with the
pre-migration and post-migration code and finding no difference.

Run-051 ran both observers simultaneously and they matched on record count, canary
presence, endpoint, body size and body sha256 — the equivalence result that justifies
the switch.

`taint_tracking.prompt_observer` in each `report.json` records which observer supplied
stage 4: `relay`, `dist-patch`, or `none`.
