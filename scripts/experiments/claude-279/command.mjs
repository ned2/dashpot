// The Bash command the fixture model asks Claude Code to run: report the
// shell's identity claims, location, and ancestry to the runner's sink.
//   node command.mjs <label> [hold ms]            holds for that long (default 200)
//   node command.mjs <label> until <label.phase>  holds until that command's
//                                                 phase has reached the runner
import { existsSync } from "node:fs";
import path from "node:path";
import { ancestry } from "./ancestry.mjs";

const label = process.argv[2] ?? "unlabelled";
const gate = process.argv[3] === "until" ? process.argv[4] : null;
const holdMs = gate ? 0 : Number(process.argv[3] ?? 200);
// The runner keeps the environment's names, and the values of the few
// variables that identify a session or process; it traces no other value.
const record = {
  kind: "command", label, cwd: process.cwd(), pid: process.pid, ppid: process.ppid, gate: gate ?? undefined,
  env: process.env, ancestry: ancestry(process.ppid),
};
const post = (phase) => fetch(process.env.SPIKE_SINK + "/command", { method: "POST", body: JSON.stringify({ ...record, phase }), signal: AbortSignal.timeout(3000) }).catch(() => {});
await post("start");
const deadline = Date.now() + 60000;
while (gate && !existsSync(path.join(process.env.SPIKE_GATES, gate)) && Date.now() < deadline) await new Promise((resolve) => setTimeout(resolve, 50));
await new Promise((resolve) => setTimeout(resolve, holdMs));
await post("end");
console.log(JSON.stringify({ label, pid: record.pid }));
