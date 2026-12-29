// Metadata-only wrapper for the Claude Code 720 run, which stands in for
// Dashpot's Claude Code publisher in the settings' hooks and in the mod. It
// hands the bytes to the real publisher, then posts what the payload says of
// its turn, and what the publisher did and cost, to the runner's sink.
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";

// Prompts, tool inputs, answers and error texts stay out of the trace.
const retained = ["session_id", "prompt_id", "turn_id", "agent_id", "cwd", "source", "reason", "stop_hook_active", "ask_id"];
const raw = readFileSync(0, "utf8");
const payload = JSON.parse(raw);
const startedAt = Date.now();
const published = spawnSync(process.env.SPIKE_PUBLISHER, [], { input: raw, encoding: "utf8", timeout: 8000 });
const endedAt = Date.now();
if (published.stdout) process.stdout.write(published.stdout);
await fetch(process.env.SPIKE_SINK, { method: "POST", signal: AbortSignal.timeout(2500), body: JSON.stringify({
  event: payload.hook_event_name,
  payload: Object.fromEntries(retained.filter((key) => key in payload).map((key) => [key, payload[key]])),
  publisher: { status: published.status, startedAt, endedAt, stderr: (published.stderr ?? "").slice(0, 400) },
}) });
process.exitCode = published.status ?? 1;
