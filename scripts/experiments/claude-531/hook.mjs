// Hook command for the Claude Code 531 permission-prompt run: posts the hook
// input's identity fields, its keys and the times it ran to the runner's sink.
// It prints nothing, so it neither answers a `PermissionRequest` nor adds to
// the conversation.
import { readFileSync, statSync } from "node:fs";

// Prompts, messages, tool inputs and transcripts stay out of the trace.
const retained = ["session_id", "hook_event_name", "cwd", "source", "reason", "error", "prompt_id", "agent_id", "agent_type",
  "tool_name", "tool_use_id", "permission_mode", "notification_type", "transcript_path"];
const startedAt = Date.now();
const payload = JSON.parse(readFileSync(0, "utf8") || "{}");
// The file's own time when the hook ran, which is what a publisher could read.
let transcript = null;
try { const { mtimeMs, size } = statSync(payload.transcript_path); transcript = { mtimeMs, size }; } catch {}
const record = {
  event: payload.hook_event_name,
  payload: Object.fromEntries(retained.filter((key) => key in payload).map((key) => [key, payload[key]])),
  payloadKeys: Object.keys(payload),
  transcript,
  startedAt,
};
try {
  await fetch(process.env.SPIKE_SINK + "/hook", { method: "POST", body: JSON.stringify(record), signal: AbortSignal.timeout(5000) });
} catch (error) {
  process.stderr.write(`hook trace failed: ${error}\n`);
}
