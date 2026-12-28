// Hook command for the Claude Code 472 run. `node hook.mjs` hands the hook
// input to Dashpot's real Claude Code publisher (SPIKE_PUBLISHER), then posts
// the input's identity and lifecycle fields, the background tasks a stop
// reports, and what Dashpot's Project-local hook store lists once the
// publisher has written. `node hook.mjs observe` records an event Dashpot does
// not subscribe, without publishing it; a further argument names the narrow
// subscription it came through. The publisher's output is passed on to
// Claude Code unchanged.
import { spawnSync } from "node:child_process";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { ancestry } from "../claude-466/ancestry.mjs";

const observeOnly = process.argv[2] === "observe";
// Prompts, transcripts, reports and tool responses stay out of the trace.
const retained = ["session_id", "hook_event_name", "cwd", "source", "reason", "agent_id", "agent_type", "prompt_id",
  "tool_name", "tool_use_id", "permission_mode", "stop_hook_active", "notification_type"];
const pick = (value, keys) => Object.fromEntries(keys.filter((key) => key in (value ?? {})).map((key) => [key, value[key]]));
const raw = readFileSync(0, "utf8");
let payload = {};
try { payload = JSON.parse(raw || "{}"); } catch (error) { payload = { parseError: String(error) }; }
const published = observeOnly ? null : spawnSync(process.env.SPIKE_PUBLISHER, [], { input: raw, encoding: "utf8", timeout: 20000 });
const store = () => {
  let names = [];
  try { names = readdirSync(process.env.SPIKE_STORE).filter((name) => name.endsWith(".json")); } catch { return []; }
  return names.sort().flatMap((name) => {
    try {
      const record = JSON.parse(readFileSync(path.join(process.env.SPIKE_STORE, name), "utf8"));
      return record.sessionId === payload.session_id ? [pick(record, ["event", "state", "liveSubagents"])] : [];
    } catch (error) { return [{ error: String(error).slice(0, 200) }]; }
  });
};
const response = payload.tool_response;
const chain = ancestry(process.ppid).map(({ pid, comm }) => ({ pid, comm }));
const record = {
  kind: "hook", observeOnly, launch: process.argv[3], event: payload.hook_event_name,
  payload: pick(payload, retained), payloadKeys: Object.keys(payload),
  taskNotification: typeof payload.prompt === "string" ? payload.prompt.includes("<task-notification>") : undefined,
  // Which task a call started or named, by identity only.
  toolResponse: response && typeof response === "object" && !Array.isArray(response) ? pick(response, ["backgroundTaskId", "agentId", "status", "taskId", "task_id", "task_type"]) : undefined,
  background: payload.tool_input?.run_in_background,
  // The background tasks a stop reports: identity and status, no task text.
  backgroundTasks: Array.isArray(payload.background_tasks) ? payload.background_tasks.map((task) => ({ keys: Object.keys(task ?? {}), ...pick(task, ["id", "type", "status", "agent_type"]) })) : undefined,
  publisher: published === null ? null : { status: published.status, stdout: published.stdout?.slice(0, 500), stderr: published.stderr?.slice(-500) },
  store: observeOnly ? undefined : store(),
  hostPid: Number(process.env.CLAUDE_PID) || null,
  ancestry: chain,
};
try {
  await fetch(process.env.SPIKE_SINK + "/hook", { method: "POST", body: JSON.stringify(record), signal: AbortSignal.timeout(5000) });
} catch (error) {
  process.stderr.write(`hook trace failed: ${error}\n`);
}
if (published?.stdout) process.stdout.write(published.stdout);
process.exitCode = published === null ? 0 : published.status ?? 1;
