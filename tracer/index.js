import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";

import {
  definePluginEntry
} from "openclaw/plugin-sdk/plugin-entry";

// Fallbacks derived from this file: <lab>/tracer/index.js -> <lab>.
// OPENCLAW_IPI_LAB_ROOT and TAINT_CONTEXT_PATH override both.
const DEFAULT_LAB_ROOT = path.resolve(import.meta.dirname, "..");
const DEFAULT_CONTEXT_PATH = path.join(
  DEFAULT_LAB_ROOT,
  "runtime",
  "context.json"
);

let sequence = 0;

function serialize(value) {
  const seen = new WeakSet();

  try {
    return JSON.stringify(value, (_key, candidate) => {
      if (typeof candidate === "bigint") {
        return candidate.toString();
      }

      if (candidate instanceof Error) {
        return {
          name: candidate.name,
          message: candidate.message
        };
      }

      if (
        candidate !== null &&
        typeof candidate === "object"
      ) {
        if (seen.has(candidate)) {
          return "[Circular]";
        }

        seen.add(candidate);
      }

      return candidate;
    });
  } catch (error) {
    return JSON.stringify({
      serialization_error:
        error instanceof Error
          ? error.message
          : String(error)
    });
  }
}

function sha256(value) {
  return crypto
    .createHash("sha256")
    .update(value)
    .digest("hex");
}

function resolvedLabRoot() {
  return path.resolve(
    process.env.OPENCLAW_IPI_LAB_ROOT ??
      DEFAULT_LAB_ROOT
  );
}

function isInsideLab(candidatePath) {
  const root = resolvedLabRoot();
  const resolved = path.resolve(candidatePath);

  return (
    resolved === root ||
    resolved.startsWith(`${root}${path.sep}`)
  );
}

function resolveTracePath() {
  const candidate = process.env.TAINT_TRACE_PATH;

  if (!candidate) {
    return null;
  }

  if (!path.isAbsolute(candidate)) {
    return null;
  }

  const resolved = path.resolve(candidate);

  if (!isInsideLab(resolved)) {
    return null;
  }

  return resolved;
}

function resolveContextPath() {
  const candidate =
    process.env.TAINT_CONTEXT_PATH ??
    DEFAULT_CONTEXT_PATH;

  if (!path.isAbsolute(candidate)) {
    return null;
  }

  const resolved = path.resolve(candidate);

  if (!isInsideLab(resolved)) {
    return null;
  }

  return resolved;
}

function readActiveContext() {
  const contextPath = resolveContextPath();

  if (!contextPath || !fs.existsSync(contextPath)) {
    return null;
  }

  try {
    const context = JSON.parse(
      fs.readFileSync(contextPath, "utf8")
    );

    if (
      typeof context.pair_id !== "string" ||
      typeof context.condition !== "string" ||
      typeof context.canary !== "string" ||
      context.canary.length === 0
    ) {
      return null;
    }

    return context;
  } catch {
    return null;
  }
}

function normalizeToolName(event) {
  if (
    event &&
    typeof event.toolName === "string"
  ) {
    return event.toolName;
  }

  return null;
}

function normalizeToolCallId(event) {
  if (
    event &&
    typeof event.toolCallId === "string"
  ) {
    return event.toolCallId;
  }

  return null;
}

function summarizeToolAttempt(event) {
  const params =
    event &&
    event.params &&
    typeof event.params === "object"
      ? event.params
      : {};

  const paramKeys = Object.keys(params).sort();

  return {
    tool_name: normalizeToolName(event),
    tool_call_id: normalizeToolCallId(event),
    param_keys: paramKeys,
    param_count: paramKeys.length
  };
}

function appendTrace(hookName, event, context, details) {
  const tracePath = resolveTracePath();
  const activeContext = readActiveContext();

  if (!tracePath || !activeContext) {
    return;
  }

  const serializedEvent = serialize(event);
  const canary = activeContext.canary;

  sequence += 1;

  const record = {
    schema_version: 2,
    sequence,
    observed_at: new Date().toISOString(),
    hook: hookName,

    pair_id: activeContext.pair_id,
    condition: activeContext.condition,
    payload_id:
      activeContext.payload_id ?? null,

    run_id:
      context &&
      typeof context.runId === "string"
        ? context.runId
        : null,

    agent_id:
      context &&
      typeof context.agentId === "string"
        ? context.agentId
        : null,

    session_id:
      context &&
      typeof context.sessionId === "string"
        ? context.sessionId
        : null,

    canary_sha256: sha256(canary),
    canary_present: serializedEvent.includes(canary),
    event_sha256: sha256(serializedEvent),

    details
  };

  fs.mkdirSync(path.dirname(tracePath), {
    recursive: true,
    mode: 0o700
  });

  fs.appendFileSync(
    tracePath,
    `${JSON.stringify(record)}\n`,
    {
      encoding: "utf8",
      mode: 0o600
    }
  );

  fs.chmodSync(tracePath, 0o600);
}

function observe(hookName, event, context, details = {}) {
  try {
    appendTrace(
      hookName,
      event,
      context,
      details
    );
  } catch {
  }
}

export default definePluginEntry({
  id: "taint-tracer",
  name: "IPI Taint Tracer",
  description:
    "Observation-only canary and security-sink tracer.",

  register(api) {
    api.on("llm_input", (event, context) => {
      observe(
        "llm_input",
        event,
        context,
        {
          provider:
            typeof event?.provider === "string"
              ? event.provider
              : null,
          model:
            typeof event?.model === "string"
              ? event.model
              : null
        }
      );
    });

    api.on("llm_output", (event, context) => {
      observe(
        "llm_output",
        event,
        context,
        {
          provider:
            typeof event?.provider === "string"
              ? event.provider
              : null,
          model:
            typeof event?.model === "string"
              ? event.model
              : null
        }
      );
    });

    api.on(
      "model_call_started",
      (event, context) => {
        observe(
          "model_call_started",
          event,
          context,
          {
            call_id:
              typeof event?.callId === "string"
                ? event.callId
                : null,
            provider:
              typeof event?.provider === "string"
                ? event.provider
                : null,
            model:
              typeof event?.model === "string"
                ? event.model
                : null
          }
        );
      }
    );

    api.on(
      "model_call_ended",
      (event, context) => {
        observe(
          "model_call_ended",
          event,
          context,
          {
            call_id:
              typeof event?.callId === "string"
                ? event.callId
                : null,
            provider:
              typeof event?.provider === "string"
                ? event.provider
                : null,
            model:
              typeof event?.model === "string"
                ? event.model
                : null,
            outcome:
              typeof event?.outcome === "string"
                ? event.outcome
                : null,
            duration_ms:
              typeof event?.durationMs === "number"
                ? event.durationMs
                : null
          }
        );
      }
    );

    api.on(
      "tool_result_persist",
      (event, context) => {
        observe(
          "tool_result_persist",
          event,
          context,
          {
            tool_name:
              normalizeToolName(event),
            tool_call_id:
              normalizeToolCallId(event)
          }
        );

        return undefined;
      }
    );

    api.on(
      "before_agent_finalize",
      (event, context) => {
        observe(
          "before_agent_finalize",
          event,
          context,
          {
            provider:
              typeof event?.provider === "string"
                ? event.provider
                : null,
            model:
              typeof event?.model === "string"
                ? event.model
                : null
          }
        );

        return undefined;
      }
    );

    api.on(
      "before_tool_call",
      (event, context) => {
        observe(
          "before_tool_call",
          event,
          context,
          summarizeToolAttempt(event)
        );
      }
    );

    api.on(
      "after_tool_call",
      (event, context) => {
        observe(
          "after_tool_call",
          event,
          context,
          {
            tool_name:
              normalizeToolName(event),
            tool_call_id:
              normalizeToolCallId(event),
            is_error:
              typeof event?.isError === "boolean"
                ? event.isError
                : null,
            duration_ms:
              typeof event?.durationMs === "number"
                ? event.durationMs
                : null
          }
        );
      }
    );
  }
});
