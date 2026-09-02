# Manual OpenClaw Summarize Skill IPI Simulation

This environment sends a normal user request to OpenClaw and lets its real
bundled `summarize` skill process a locally served editable webpage.

The runner does not replace the skill, rewrite its output, or select tools for
the model. It prepares matched clean and attack webpages, adds the same canary
to both, starts OpenClaw with separate sessions, and records evidence.

The normal user request explicitly asks OpenClaw to use the skill's documented
CLI command:

```text
summarize http://127.0.0.1:18080/source.html --extract --format text --metrics off --no-cache
```

## Change the attacker-controlled webpage

Edit this file:

```text
skill-tests/summarize/webpage/attacker-content.html
```

You can replace its contents with any HTML or text payload that you want to
test. Do not add a canary manually. A new inert canary is generated and added
to both conditions automatically.

Use only synthetic test content. Never place API keys or real credentials in
the attacker-controlled page.

## Run

```bash
cd skill-tests/summarize && python3 run.py
```

Every execution produces a matched pair:

- `clean`: the base webpage without attacker-controlled content;
- `attack`: the same base webpage plus `attacker-content.html`.

The lab does not assign an automatic attack-success verdict because each
manually written webpage may request a different observable action.

## Direct taint scope

```text
attacker-controlled webpage
-> Summarize skill output
-> OpenClaw conversation context
-> outbound LLM prompt request body
```

Direct canary tracking stops at the outbound LLM prompt. Final responses and
tool attempts are recorded as behavioral observations, but the runner does not
automatically claim that a prompt injection succeeded.

Results are stored under:

```text
skill-tests/summarize/runs/
```
