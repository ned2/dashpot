// Metadata-only hook publisher for the Claude Code 279 experiment.
// Reads the hook payload from stdin and posts every key it carries, the values
// of its identity and location fields, what Claude Code's own metadata file
// says of the sub-agent at that moment, this process's environment, and its
// ancestry to the runner's sink.
import { readFileSync } from "node:fs";
import path from "node:path";
import { ancestry } from "./ancestry.mjs";
import { metadata } from "./metadata.mjs";

// Prompts, transcripts, and tool responses stay out of the trace. Of a tool
// call's input only the fixture's own markers are kept: the label a Bash
// command reports under, whether it changes directory, and the paths the file
// and worktree tools name.
const retained = ["session_id", "hook_event_name", "cwd", "source", "reason", "agent_id", "agent_type", "prompt_id",
  "tool_name", "tool_use_id", "permission_mode", "stop_hook_active", "old_cwd", "new_cwd",
  "transcript_path", "agent_transcript_path", "worktree_path", "worktree_name"];
let payload = {};
try { payload = JSON.parse(readFileSync(0, "utf8") || "{}"); } catch (error) { payload = { parseError: String(error) }; }
const input = payload.tool_input ?? {};
const text = typeof input.command === "string" ? input.command : null;
const file = payload.agent_id && payload.transcript_path
  ? path.join(payload.transcript_path.replace(/\.jsonl$/, ""), "subagents", `agent-${payload.agent_id}.meta.json`) : null;
let found = file ? metadata(file) : undefined;
// Where a scenario asks, a start hook that finds no metadata file waits for
// one, which says whether the file is written while the hook still runs.
const asked = Date.now();
const patience = payload.hook_event_name === "SubagentStart" ? Number(process.env.SPIKE_METADATA_WAIT ?? 0) : 0;
while (found?.error && Date.now() - asked < patience) {
  await new Promise((resolve) => setTimeout(resolve, 50));
  found = metadata(file);
}
const record = {
  kind: "hook",
  event: payload.hook_event_name,
  payload: Object.fromEntries(retained.filter((key) => key in payload).map((key) => [key, payload[key]])),
  payloadKeys: Object.keys(payload),
  toolInput: payload.tool_input === undefined ? undefined : {
    keys: Object.keys(input),
    label: text?.match(/command\.mjs ([a-z0-9-]+)/)?.[1],
    changesDirectory: text === null ? undefined : /(^|\s)cd /.test(text),
    filePath: input.file_path, path: input.path, isolation: input.isolation, cwd: input.cwd,
    runInBackground: input.run_in_background,
  },
  // The sub-agent an Agent call started, as its result names it.
  startedAgent: payload.tool_name === "Agent" ? payload.tool_response?.agentId : undefined,
  metadata: found, waitedMs: patience ? Date.now() - asked : undefined,
  env: process.env,
  cwd: process.cwd(),
  pid: process.pid,
  ancestry: ancestry(process.ppid),
};
try {
  await fetch(process.env.SPIKE_SINK + "/hook", { method: "POST", body: JSON.stringify(record), signal: AbortSignal.timeout(3000) });
} catch (error) {
  process.stderr.write(`hook publish failed: ${error}\n`);
}
