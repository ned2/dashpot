// The hook command of the Claude Code 1014 run: hands the hook input to
// Dashpot's real publisher, reports the event's identity and location with the
// publisher's answer to the runner, and passes that answer on unchanged.
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";

const raw = readFileSync(0, "utf8");
const payload = JSON.parse(raw);
const published = spawnSync(process.env.SPIKE_PUBLISHER, [], { input: raw, encoding: "utf8", timeout: 20000 });
const kept = ["session_id", "cwd", "source", "reason", "agent_id"];
await fetch(process.env.SPIKE_SINK, { method: "POST", signal: AbortSignal.timeout(5000), body: JSON.stringify({
  event: payload.hook_event_name, payload: Object.fromEntries(kept.filter((key) => key in payload).map((key) => [key, payload[key]])),
  host: Number(process.env.CLAUDE_PID) || null, publisher: { status: published.status, stdout: published.stdout, stderr: published.stderr?.slice(-1000) } }) }).catch(() => {});
if (published.stdout) process.stdout.write(published.stdout);
process.exitCode = published.status ?? 1;
