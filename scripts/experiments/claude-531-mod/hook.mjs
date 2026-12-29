// Hook command of the Issue #531 mod run: posts which hook ran, for which
// session and Sub-agent, and the mark its command names, to the runner's sink.
// It prints nothing unless SPIKE_DECIDE is set, so it neither answers a
// `PermissionRequest` nor adds to the conversation. Prompts, messages and commands stay out of the trace.
import { readFileSync } from "node:fs";

const at = Date.now();
const payload = JSON.parse(readFileSync(0, "utf8") || "{}");
const record = {
  event: payload.hook_event_name, at, session: payload.session_id, agent: payload.agent_id ?? null, tool: payload.tool_name ?? null,
  mark: payload.tool_input?.command?.match(/marks\/(\S+)/)?.[1] ?? null, reason: payload.source ?? payload.reason ?? null,
};
try {
  await fetch(process.env.SPIKE_SINK, { method: "POST", body: JSON.stringify(record), signal: AbortSignal.timeout(5000) });
} catch (error) {
  process.stderr.write(`hook trace failed: ${error}\n`);
}
if (process.env.SPIKE_DECIDE && record.event === "PermissionRequest") {
  process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: "PermissionRequest", decision: { behavior: process.env.SPIKE_DECIDE } } }));
}
