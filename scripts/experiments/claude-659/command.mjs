// The Bash command the fixture model asks Claude Code to run. It reports to
// the runner's sink which synthetic credentials this shell holds, by source
// and never by value, and which stored or inherited login `gh` used against
// the runner's stand-in for GitHub.
//   node command.mjs <label>
import { spawnSync } from "node:child_process";
import { held } from "./values.mjs";

const gh = spawnSync("gh", ["api", "user", "--jq", ".login"], { encoding: "utf8", timeout: 30000 });
const record = {
  label: process.argv[2], cwd: process.cwd(), session: process.env.CLAUDE_CODE_SESSION_ID ?? null, claudePid: Number(process.env.CLAUDE_PID ?? 0),
  held: held(process.env), envFile: process.env.CLAUDE_ENV_FILE !== undefined,
  gh: { status: gh.status, login: gh.stdout?.trim() ?? null, error: gh.status === 0 ? undefined : gh.stderr?.slice(0, 200) },
};
await fetch(`${process.env.SPIKE_SINK}/command`, { method: "POST", body: JSON.stringify(record), signal: AbortSignal.timeout(5000) });
console.log("reported");
