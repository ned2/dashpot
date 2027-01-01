// Ask the shared start guard about this process, and print what it read and
// answered as one line. It names variables, never their values.
//
//   node probe.mjs
import { readFileSync } from "node:fs";
import { ancestry } from "../codex-663/ancestry.mjs";
import { refuseInsideHarness } from "../start-guard.mjs";

const read = (file) => { try { return readFileSync(file, "utf8"); } catch { return ""; } };
const field = (name) => read("/proc/self/status").match(new RegExp(`^${name}:\\s*(\\d+)$`, "m"))?.[1] ?? null;
const refusal = (() => { try { refuseInsideHarness(); return null; } catch (error) { return error.message; } })();
console.log(`GUARD ${JSON.stringify({
  refusal, pid: process.pid, noNewPrivs: field("NoNewPrivs"), seccomp: field("Seccomp"),
  // The processes the walk sees, nearest first. It leaves out pid 1.
  above: ancestry(process.ppid, 64, 1).map(({ comm }) => comm), pid1: read("/proc/1/comm").trim(),
  codexVariables: Object.keys(process.env).filter((name) => name.startsWith("CODEX_")).sort(),
})}`);
