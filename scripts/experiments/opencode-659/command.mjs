// The shell command the fixture model asks OpenCode to run. It reports to the
// runner's sink the length of each synthetic variable it has, never a value,
// and with `gh` what `gh` can do: which login's token it finds, by length,
// and whether a request with it works. With `print` it prints GH_TOKEN, the
// one command of the run that puts a synthetic value in its own output.
//
// Usage: node command.mjs <label> <sink URL> [gh <host> | print]
import { spawnSync } from "node:child_process";

const [label, sink, mode, host] = process.argv.slice(2);
const vars = Object.fromEntries(Object.entries(process.env).filter(([name]) => name === "GH_TOKEN" || name === "GH_CONFIG_DIR" || name.startsWith("DASHPOT_SPIKE_"))
  .map(([name, value]) => [name, value.length]));
const record = { label, pid: process.pid, sessionID: process.env.OPENCODE_SESSION_ID ?? null, vars };
if (mode === "gh") {
  const gh = (...args) => spawnSync("gh", args, { encoding: "utf8", timeout: 20000 });
  const token = gh("auth", "token", "--hostname", host);
  const status = gh("auth", "status", "--hostname", host);
  record.gh = { tokenExit: token.status, tokenLength: token.stdout.trim().length, statusExit: status.status, apiExit: gh("api", "user", "--hostname", host).status };
}
await fetch(sink, { method: "POST", body: JSON.stringify(record), signal: AbortSignal.timeout(5000) });
console.log(mode === "print" ? process.env.GH_TOKEN : JSON.stringify({ label }));
