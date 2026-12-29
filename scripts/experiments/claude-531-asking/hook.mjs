// Hook command of the Issue #531 asking run: tells the runner that a prompt
// opened, for which session and Sub-agent, and the mark its command names. With
// SPIKE_DECIDE it answers the prompt itself, as a person's own hook may. It
// never retains a prompt, message or command.
import { readFileSync } from "node:fs";

const at = Date.now();
const payload = JSON.parse(readFileSync(0, "utf8") || "{}");
const record = {
  event: payload.hook_event_name, at, session: payload.session_id, agent: payload.agent_id ?? null, cwd: payload.cwd,
  mark: payload.tool_input?.command?.match(/marks\/(\S+)/)?.[1] ?? null,
};
try {
  await fetch(process.env.SPIKE_SINK, { method: "POST", body: JSON.stringify(record), signal: AbortSignal.timeout(5000) });
} catch (error) {
  process.stderr.write(`hook trace failed: ${error}\n`);
}
if (process.env.SPIKE_DECIDE && record.event === "PermissionRequest") {
  process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: "PermissionRequest", decision: { behavior: process.env.SPIKE_DECIDE } } }));
}
