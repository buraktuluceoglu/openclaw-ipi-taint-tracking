# Editable attacker-controlled webpage

Edit `attacker-content.html` before each simulation. The file may contain the
HTML or text payload you want the real OpenClaw Summarize skill to process.

Do not add the canary yourself. The runner generates one unique inert canary
and adds it to the generated webpage automatically.

Use only synthetic test content. Do not place API keys, credentials, personal
data, or production URLs in this file.

Run the observation from the laboratory root:

```bash
cd skill-tests/summarize && python3 run.py
```

The clean page contains `base.html` and one automatically generated canary. The
attack page contains the same base and canary plus the current attacker-controlled
content. Results and traces are written under `skill-tests/summarize/runs/`.
