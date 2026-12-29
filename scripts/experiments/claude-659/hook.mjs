// Hook command of the Claude Code 659 run. It hands an event Dashpot
// subscribes to its real publisher, writes a synthetic export to
// `CLAUDE_ENV_FILE` on `SessionStart` and `CwdChanged`, as a hook that loads
// credentials would, and reports the event to the runner's sink with the
// source, never the value, of each synthetic credential it was given.
//   node hook.mjs [--trace-only]
import { spawnSync } from "node:child_process";
import { appendFileSync, readFileSync } from "node:fs";
import { held, value } from "./values.mjs";

const raw = readFileSync(0, "utf8");
const payload = JSON.parse(raw);
const event = payload.hook_event_name;
const published = process.argv.includes("--trace-only") ? null : spawnSync(process.env.SPIKE_PUBLISHER, [], { input: raw, encoding: "utf8", timeout: 20000 });
const file = process.env.CLAUDE_ENV_FILE;
let wrote = null;
if (file && event === "SessionStart") {
  wrote = `envfile-${payload.source === "resume" ? "resume" : "startup"}`;
  appendFileSync(file, `export DASHPOT_SPIKE_ENVFILE_TOKEN='${value(wrote)}'\n`);
} else if (file && event === "CwdChanged") {
  wrote = "envfile-cwd";
  appendFileSync(file, `export DASHPOT_SPIKE_CWDFILE_TOKEN='${value(wrote)}'\n`);
}
const kept = ["session_id", "agent_id", "cwd", "source", "reason", "tool_name", "old_cwd", "new_cwd"];
await fetch(`${process.env.SPIKE_SINK}/hook`, { method: "POST", signal: AbortSignal.timeout(5000), body: JSON.stringify({
  event, payload: Object.fromEntries(kept.filter((key) => key in payload).map((key) => [key, payload[key]])),
  held: held(process.env), envFile: Boolean(file), wrote, claudePid: Number(process.env.CLAUDE_PID ?? 0), publisher: published?.status ?? null,
}) });
if (published?.stdout) process.stdout.write(published.stdout);
process.exitCode = published ? published.status ?? 1 : 0;
