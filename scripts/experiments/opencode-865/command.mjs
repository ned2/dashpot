// The shell command each shell of the Issue #865 run runs. It reports the
// session identity variables it has, the processes above it, and what
// `dashpot work start` does there: first with the Dashpot from before the
// change, then with this checkout's. With `--held` it waits first for the
// runner, which replaces the server meanwhile, and reports the processes above
// it once more. It sends the values of the identity variables, which name
// sessions and processes, to the runner's loopback sink; the runner records
// whose each one is, never the value.
//
// Usage: node command.mjs <label> [--held]
import { spawnSync } from "node:child_process";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { ancestry } from "../opencode-163/ancestry.mjs";

const NAMES = ["OPENCODE_SESSION_ID", "OPENCODE", "DASHPOT_OPENCODE_PID", "DASHPOT_AGENT_SESSION", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID"];
const [label, held] = process.argv.slice(2);
const above = () => ancestry(process.ppid).map(({ pid, comm, cmdline, outside }) => ({ pid, comm, cmdline: cmdline ?? null, outside: outside ?? false }));
const post = (phase, extra) => fetch(`${process.env.SPIKE_SINK}/command`, { method: "POST", body: JSON.stringify({ label, phase, ...extra }), signal: AbortSignal.timeout(5000) });

const variables = Object.fromEntries(NAMES.filter((name) => process.env[name] !== undefined).map((name) => [name, process.env[name]]));
await post("start", { variables, above: above() });
if (held) {
  const end = Date.now() + 180000;
  while (!existsSync(path.join(process.env.SPIKE_GATES, label)) && Date.now() < end) await new Promise((resolve) => setTimeout(resolve, 100));
}
const work = path.join(process.cwd(), ".dashpot", "state", "work");
const active = () => { try { return readdirSync(work).filter((name) => name.endsWith(".json")).map((name) => JSON.parse(readFileSync(path.join(work, name), "utf8"))).map(({ harness, sessionId }) => ({ harness, sessionId })); } catch { return []; } };
const results = {};
for (const install of ["before", "after"]) {
  const ran = spawnSync(path.join(process.env.SPIKE_INSTALLS, install, "bin", "dashpot"), ["work", "start", "issue-1"], { encoding: "utf8", timeout: 60000 });
  results[install] = { status: ran.status, output: (ran.stdout + ran.stderr).trim(), active: active() };
  if (ran.status === 0) spawnSync(path.join(process.env.SPIKE_INSTALLS, "before", "bin", "dashpot"), ["work", "stop"], { timeout: 60000 });
}
await post("end", { above: above(), results });
console.log(JSON.stringify({ label }));
