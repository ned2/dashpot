// Metadata-only hook wrapper for the Codex 720 goal-turn run. Hands the hook's
// bytes to Dashpot's real Codex publisher, then posts what the payload says of
// its turn, and what the publisher did and cost, to the runner's sink.
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";

// Prompts, tool inputs, token counts and error texts stay out of the trace.
const retained = ["session_id", "thread_id", "turn_id", "agent_id", "cwd", "source", "reason", "kind", "status", "attempt_number"];
const raw = readFileSync(0, "utf8");
const payload = JSON.parse(raw);
const startedAt = performance.now();
const published = spawnSync(process.env.SPIKE_PUBLISHER, [], { input: raw, encoding: "utf8", timeout: 8000 });
const ms = Math.round(performance.now() - startedAt);
if (published.stdout) process.stdout.write(published.stdout);
await fetch(process.env.SPIKE_SINK + "/hook", { method: "POST", signal: AbortSignal.timeout(2500), body: JSON.stringify({
  event: payload.hook_event_name,
  payload: Object.fromEntries(retained.filter((key) => key in payload).map((key) => [key, payload[key]])),
  payloadKeys: Object.keys(payload).sort(),
  publisher: { status: published.status, ms, stderr: (published.stderr ?? "").slice(0, 400) },
}) });
process.exitCode = published.status ?? 1;
