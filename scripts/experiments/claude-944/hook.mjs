// A hook command of the Claude Code 944 experiment. As `hook.mjs probe <id>`
// it only reports that Claude Code ran the handler <id>. Otherwise it stands
// where Dashpot's publisher is bound: it hands the input to the real one,
// reports how that ended and how long it took, and passes its output and exit
// status on. SPIKE_PUBLISHER_FAILS names a way to fail in its place.
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";

const raw = readFileSync(0, "utf8");
const payload = JSON.parse(raw);
const probe = process.argv[2] === "probe" ? process.argv[3] : null;
const kept = ["session_id", "hook_event_name", "agent_id", "agent_type", "tool_name", "tool_use_id", "permission_mode", "tool_input"];
const record = { probe, payload: Object.fromEntries(kept.filter((key) => key in payload).map((key) => [key, payload[key]])), payloadKeys: Object.keys(payload) };
if (payload.hook_event_name !== "PreToolUse") delete record.payload.tool_input;
const post = (extra) => fetch(process.env.SPIKE_SINK + "/hook", { method: "POST", body: JSON.stringify({ ...record, ...extra }), signal: AbortSignal.timeout(5000) }).catch(() => {});
const fails = payload.hook_event_name === "PreToolUse" ? process.env.SPIKE_PUBLISHER_FAILS : undefined;
if (probe) {
  await post({});
} else if (fails) {
  await post({ fails });
  if (fails === "hang") await new Promise((resolve) => setTimeout(resolve, 60000));
  if (fails === "garbage") process.stdout.write("{not json");
  if (fails === "error") { process.stderr.write("fixture failure\n"); process.exitCode = 1; }
} else {
  const began = process.hrtime.bigint();
  const published = spawnSync(process.env.SPIKE_PUBLISHER, process.argv.slice(2), { input: raw, encoding: "utf8", timeout: 20000 });
  await post({ publisher: { status: published.status, signal: published.signal, stdout: published.stdout, stderr: published.stderr, ms: Number(process.hrtime.bigint() - began) / 1e6 } });
  if (published.stdout) process.stdout.write(published.stdout);
  process.exitCode = published.status ?? 1;
}
