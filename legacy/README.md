# Superseded approach

`patch_prompt_boundary.py` installed an observation patch into OpenClaw own
bundled JavaScript so that outbound model requests could be recorded. It
worked, and it is kept here because the project history is part of the
result, but it is no longer used.

The objection was not that it was fragile. It was that a measurement taken
from patched software is a statement about the patched software, not about
the version people run. An intermediate attempt to avoid patching by
preloading a wrapper around `globalThis.fetch` failed for a concrete reason:
model calls always take the runtime dispatcher branch and never reach that
function. Forcing them onto it would have disabled the pinned-DNS
dispatcher, which is a worse intervention than the patch it was meant to
replace.

`probe/relay.py` replaced it by moving the observation point outside the
process entirely. Before the patch was removed the two were run side by side
and shown to produce byte-identical evidence; the patched file was then
restored to stock and its hash checked against the recorded original.
