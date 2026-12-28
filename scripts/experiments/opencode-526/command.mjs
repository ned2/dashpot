// The shell command the fixture model asks OpenCode to run. It reports the
// command's identity variables and location to the runner's sink when it
// starts, holds for the given time, and then runs the given Dashpot command
// from that shell, as the Issue-work skill does (`-- work show`); it reports
// the exit status and output when it ends. Copied from opencode-479, without
// the environment markers and the `exec` form this run does not use.
//
// Usage: node command.mjs <label> [holdMs] [-- dashpot arguments...]
import { spawnSync } from "node:child_process";

const NAMES = ["OPENCODE_SESSION_ID", "OPENCODE", "DASHPOT_OPENCODE_PID"];
const label = process.argv[2] ?? "unlabelled";
const split = process.argv.indexOf("--");
const rest = split >= 0 ? process.argv.slice(split + 1) : null;
const holdMs = Number((split >= 0 ? process.argv.slice(3, split) : process.argv.slice(3))[0] ?? 0);
const record = { label, cwd: process.cwd(), pid: process.pid, startedAt: Date.now(),
  env: Object.fromEntries(NAMES.map((name) => [name, process.env[name] ?? null])) };
const post = (phase, extra = {}) => fetch(process.env.SPIKE_SINK + "/command", { method: "POST",
  body: JSON.stringify({ ...record, ...extra, phase }), signal: AbortSignal.timeout(3000) }).catch(() => {});
await post("start");
await new Promise((resolve) => setTimeout(resolve, holdMs));
if (rest) {
  const result = spawnSync(process.env.SPIKE_DASHPOT, rest, { encoding: "utf8", timeout: 60000 });
  await post("end", { endedAt: Date.now(), dashpot: { args: rest, status: result.status, stdout: result.stdout, stderr: result.stderr } });
} else {
  await post("end", { endedAt: Date.now() });
}
console.log(JSON.stringify({ label }));
