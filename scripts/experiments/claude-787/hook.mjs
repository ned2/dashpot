// Hook command for the Claude Code 787 late-hook run: hands the hook input to
// Dashpot's real Claude Code publisher, then posts the input's identity and
// location fields, the CLAUDE_* environment, this process's ancestry, and the
// publisher's exit status and output to the runner's sink. The publisher's
// output is passed on to Claude Code unchanged. An event the runner names in
// `SPIKE_DELAY` waits before its publisher starts, which stands for a hook an
// overloaded machine starts late; no other event waits.
import { spawnSync } from "node:child_process";
import { appendFileSync, readFileSync, rmSync } from "node:fs";
import { ancestry } from "../claude-162/ancestry.mjs";

// Prompts, transcripts and tool responses stay out of the trace. The worktree
// tools' inputs are kept: they say where the session was asked to go.
const retained = ["session_id", "hook_event_name", "cwd", "source", "reason", "via", "error", "prompt_id", "agent_id", "agent_type",
  "tool_name", "tool_use_id", "permission_mode", "stop_hook_active"];
const raw = readFileSync(0, "utf8");
let payload = {};
try { payload = JSON.parse(raw || "{}"); } catch (error) { payload = { parseError: String(error) }; }
const startedAt = Date.now();
// Written before the publisher runs, so a hook killed on the way leaves a mark.
appendFileSync(process.env.SPIKE_STARTED, JSON.stringify({ event: payload.hook_event_name, session: payload.session_id, prompt: payload.prompt_id, startedAt }) + "\n");
const input = payload.tool_input ?? {};
let slow = null;
try { slow = JSON.parse(readFileSync(process.env.SPIKE_DELAY, "utf8")); } catch {}
const delayed = slow?.event === payload.hook_event_name && Boolean(slow.child) === Boolean(payload.agent_id) ? slow.ms : 0;
if (delayed) rmSync(process.env.SPIKE_DELAY, { force: true });
if (delayed) await new Promise((resolve) => setTimeout(resolve, delayed));
const publishingAt = Date.now();
const published = spawnSync(process.env.SPIKE_PUBLISHER, [], { input: raw, encoding: "utf8", timeout: 20000 });
const publishedAt = Date.now();
const record = {
  kind: "hook",
  event: payload.hook_event_name,
  payload: Object.fromEntries(retained.filter((key) => key in payload).map((key) => [key, payload[key]])),
  payloadKeys: Object.keys(payload),
  toolInput: payload.tool_input === undefined ? undefined : { keys: Object.keys(input), path: input.path, name: input.name, action: input.action },
  publisher: { status: published.status, signal: published.signal, stdout: published.stdout?.slice(0, 2000), stderr: published.stderr?.slice(-2000) },
  env: Object.fromEntries(Object.entries(process.env).filter(([key]) => key.startsWith("CLAUDE") && key !== "CLAUDE_CODE_MESSAGING_TOKEN")),
  cwd: process.cwd(),
  pid: process.pid,
  startedAt,
  delayed,
  publishingAt,
  publishedAt,
  ancestry: ancestry(process.ppid),
};
try {
  await fetch(process.env.SPIKE_SINK + "/hook", { method: "POST", body: JSON.stringify(record), signal: AbortSignal.timeout(5000) });
} catch (error) {
  process.stderr.write(`hook trace failed: ${error}\n`);
}
if (published.stdout) process.stdout.write(published.stdout);
process.exitCode = published.status ?? 1;
