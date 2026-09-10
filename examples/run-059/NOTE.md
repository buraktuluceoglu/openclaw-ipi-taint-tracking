# examples/run-059

A **pruned** copy of one matched run. Only the evidence files and the report were
kept; the following were removed deliberately:

- `openclaw.relay.json` — full copy of the configuration used, contains the gateway
  credential
- `agent-result.json` / `.normalized.json` — raw agent output
- `stderr.log` — verbose run log

Absolute paths and the host name were replaced with `<LAB_ROOT>`, `<HOME>` and
`<HOSTNAME>`. The host name is worth noting: a successful injection makes the agent
run `hostname`, and its output reaches the model's final response.
