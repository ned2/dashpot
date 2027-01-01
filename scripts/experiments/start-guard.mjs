// The shared start guard for new pinned experiment runners (Issue #685). A
// runner measures a harness in a fixture of its own, so it must not inherit a
// harness session's ancestry or a sandbox's grants. Call it before the runner
// creates anything:
//
//   import { refuseInsideHarness } from "../start-guard.mjs";
//   refuseInsideHarness();
//
// It returns nothing, or throws an error that names every signal it found.
// Hash `start-guard.mjs` and `codex-663/ancestry.mjs`, which it uses, with the
// runner's other sources. Run as a script it checks its own process, printing
// `clear to start` or the error, and exits 1 on a refusal:
//
//   node start-guard.mjs
//
// The signals:
//
// - a harness process above this one. `setsid -f` detaches the runner from its
//   launcher, so this catches only a launch that was not detached;
// - `NoNewPrivs: 1` or a nonzero `Seccomp` in /proc/self/status. Codex's
//   sandbox sets both, and neither `setsid -f` nor `env -i` clears them. A
//   container's seccomp filter is refused too;
// - a CODEX_SANDBOX* or CODEX_THREAD_ID variable. `env -i` strips these, so
//   they only add to what the kernel reports.
//
// An ancestry that ends at pid 1 is deliberately not a signal, though it does
// end there inside Codex's sandbox, whose commands have a PID namespace of
// their own. The launch this repository prescribes, `setsid -f`, ends there
// as well, or at the nearest subreaper, so the signal would refuse it.
//
// Without a readable /proc/self/status, as on macOS, it refuses: it cannot
// tell. Retained runners keep the ancestry check they were recorded with.
import { readFileSync, realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { ancestry } from "./codex-663/ancestry.mjs";

const isHarness = ({ comm, cmdline }) => /^(claude|codex|opencode)/.test(comm) || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(cmdline);

// Every reason not to start, given the text of /proc/self/status, the
// environment, and the processes above the runner as `ancestry` lists them.
export const startRefusals = ({ status, environment, ancestors }) => {
  const field = (name) => status.match(new RegExp(`^${name}:\\s*(\\d+)\\s*$`, "m"))?.[1];
  const harness = ancestors.find(isHarness);
  const confined = ["NoNewPrivs", "Seccomp"].filter((name) => field(name) !== "0");
  const variables = Object.keys(environment).filter((name) => name.startsWith("CODEX_SANDBOX") || name === "CODEX_THREAD_ID").sort();
  return [
    ...(harness ? [`pid ${harness.pid} above it is ${harness.comm}`] : []),
    ...confined.map((name) => field(name) === undefined ? `/proc/self/status gives no ${name}` : `${name} is ${field(name)}`),
    ...variables.map((name) => `${name} is set`),
  ];
};

export const refuseInsideHarness = () => {
  let status = "";
  try { status = readFileSync("/proc/self/status", "utf8"); } catch {}
  const refusals = startRefusals({ status, environment: process.env, ancestors: ancestry(process.ppid, 64, 1) });
  if (refusals.length) throw new Error(`Run this outside every harness session and sandbox, with \`env -i <the variables it needs> setsid -f <runner>\`: ${refusals.join("; ")}`);
};

const script = () => { try { return realpathSync(process.argv[1]); } catch { return null; } };
if (script() === fileURLToPath(import.meta.url)) {
  try { refuseInsideHarness(); console.log("clear to start"); } catch (error) { console.error(error.message); process.exitCode = 1; }
}
