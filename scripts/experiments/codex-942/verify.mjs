// Independent verifier for the Codex 942 restart trace. Checks the recorded
// hooks, model requests, `dashpot work` answers and Dashpot views against the
// claims the harness reference and ADR 0255 make for the pinned release,
// without importing the runner or Dashpot.
//
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const strict = process.argv.includes("--strict");
const [tracePath] = process.argv.slice(2).filter((argument) => argument !== "--strict");
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind) => records.filter((record) => record.kind === kind);
const one = (kind, predicate = () => true) => {
  const found = of(kind).filter(predicate);
  assert.equal(found.length, 1, `exactly one ${kind} record`);
  return found[0];
};
const MAIN = "$ROOT/repository";
const ISSUE_A = "$ROOT/repository.worktrees/issue-a";
const ISSUE_B = "$ROOT/repository.worktrees/issue-b";
const ISSUE_C = "$ROOT/repository.worktrees/issue-c";
const checks = [];
const check = (claim, test) => { test(); checks.push(claim); };

// The trace names the exact sources and release that produced it.
const environment = one("environment");
assert.equal(environment.version, "codex-cli 0.180.0");
assert.match(environment.binaryTarget, /\/0\.180\.0-x86_64-unknown-linux-musl\/bin\/codex$/);
assert.match(environment.binarySHA256, /^[0-9a-f]{64}$/);
const scripts = ["codex-942/run.mjs", ...["hook.mjs", "command.mjs", "ancestry.mjs", "uds-websocket.mjs"].map((file) => `codex-663/${file}`)];
const modules = ["hook.py", ...["hook_publish.py", "hook_records.py", "hook_scan.py", "deferred_end.py", "orphaned_runs.py", "ended_run_notices.py", "work.py", "work_store.py",
  "work_reconciliation.py", "liveness.py", "processes.py", "harnesses.py"].map((file) => `sessions/${file}`)].map((file) => `src/dashpot/${file}`);
assert.deepEqual(Object.keys(environment.sourceSHA256).sort(), [...scripts, ...modules].sort());
assert.deepEqual(one("sources.after").sourceSHA256, environment.sourceSHA256, "no source changed during the run");
const digestOf = (file) => existsSync(file) ? createHash("sha256").update(readFileSync(file)).digest("hex") : null;
// The experiment's scripts change only with a new trace, so they must match.
for (const file of scripts) assert.equal(digestOf(path.resolve(here, "..", file)), environment.sourceSHA256[file], `${file} matches the hash the run recorded`);
// Dashpot's modules keep changing after the trace is retained; a difference
// is reported, and fails only under --strict.
const checkout = path.resolve(here, "..", "..", "..");
const drifted = modules.filter((file) => digestOf(path.join(checkout, file)) !== environment.sourceSHA256[file]);
assert(!(strict && drifted.length), `Dashpot modules differ from the run's: ${drifted.join(", ")}`);

const restarts = Object.fromEntries(["idle", "cut"].map((label) => [label, one("daemon.restart", (record) => record.label === label)]));
const daemons = [one("daemon.ready").pid, restarts.idle.after, restarts.cut.after];
const turnOf = (label) => one("turn.start", (record) => record.label === label);
const threads = Object.fromEntries(["reload", "elsewhere", "resumed", "unbound", "cut"].map((name) => [name, turnOf(`${name}-bind`).threadId]));
// A session's hooks between two receipts, with the daemon that ran each.
const hostOf = (hook) => hook.ancestry.map((entry) => entry.pid).find((pid) => daemons.includes(pid)) ?? null;
const hooksOf = (name, from, to = Infinity) => of("hook").filter((record) => record.payload.session_id === threads[name] && record.receipt > from && record.receipt < to);
const namesOf = (hooks) => hooks.map((hook) => hook.event).filter((event) => event !== "PostModelRequest" && event !== "PostToolUse");
const requests = (label) => {
  const found = of("model.request").filter((record) => record.label === label);
  assert(found.length > 0, `${label}: the model was asked`);
  return found;
};
const turnHooks = (name, label) => {
  const from = turnOf(label).receipt;
  const stop = hooksOf(name, from).find((hook) => hook.event === "Stop");
  assert(stop, `${label} stopped`);
  return hooksOf(name, from, stop.receipt + 1);
};
const view = (label) => {
  const found = one("dashpot.view", (record) => record.label === label);
  assert.equal(found.status, 0);
  return found.agentRuns;
};
const runOn = (label, issue) => {
  const runs = view(label).filter((run) => run.issueId === `I_fixture_${issue}`);
  assert.equal(runs.length, 1, `${label}: one run on Issue ${issue}`);
  return runs[0];
};
const state = (label, issue) => { const run = runOn(label, issue); return [run.processOrSession, run.workingDirectory, run.orphaned]; };
const daemon = (index) => `codex pid ${daemons[index]}`;
// The hook printed the message, and every request of the turn carries that
// one message, whole, in a developer message.
const told = (name, start, label, issue, worktree) => {
  assert.deepEqual([start.event, start.payload.source], ["SessionStart", "resume"]);
  assert(start.publisher.stdout.startsWith('{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "Dashpot: '), `${name}: the hook spoke`);
  const [message, ...more] = requests(label)[0].messages;
  assert(message, `${label}: the model was told`);
  assert.equal(more.length, 0);
  assert.deepEqual([message.role, message.turn], ["developer", true]);
  for (const request of requests(label)) assert.deepEqual(request.messages, [message], label);
  assert(message.text.includes(`'dashpot work start fixture-${issue}'`), "it names the command and the Issue");
  assert(message.text.includes(` at ${worktree}, is still listed`), "it names the run's Worktree");
};
const probes = (label) => requests(label).map((request) => request.probe?.work).filter(Boolean);
const recovered = (label, issue, answer) => {
  const [start, show] = probes(label);
  assert.deepEqual([start.args, start.status, start.stdout.trim()], [["work", "start", String(issue)], 0, answer]);
  assert.deepEqual([show.args, show.status], [["work", "show"], 0]);
};

check("The run finished, every hook reached Dashpot's real publisher and exited 0, and no fixture process or shared daemon entry was left", () => {
  one("completed");
  assert.equal(of("runner.error").length + of("server.error").length, 0);
  for (const record of of("hook")) assert.deepEqual([record.publisher.status, record.publisher.stderr], [0, ""], record.event);
  assert(of("model.request").every((record) => !record.missing));
  assert.deepEqual(one("cleanup.left").processes, []);
  assert.deepEqual(one("cleanup.remaining").pids, []);
  const shared = one("shared-daemon-dir");
  assert.deepEqual([shared.ownBound, shared.ownBefore, shared.ownLeft], [true, 0, 0]);
});

check("The updater was off throughout, and each restart replaced the daemon with a new process", () => {
  const settings = of("daemon.settings").map((record) => record.settings);
  assert.deepEqual(settings, [{ updater: { autoUpdateEnabled: false } }, { shutdownGraceSeconds: 2, updater: { autoUpdateEnabled: false } }]);
  assert.equal(new Set(daemons).size, 3);
  for (const [index, label] of ["idle", "cut"].entries()) assert.deepEqual([restarts[label].status, restarts[label].before, restarts[label].beforeGone], [0, daemons[index], true]);
});

check("The replacement reloaded every idle thread and ran no hook doing so, and each bound thread's run was left orphaned under the first daemon", () => {
  const reload = one("threads.loaded");
  assert.deepEqual([...reload.loaded].sort(), Object.entries(threads).filter(([name]) => name !== "cut").map(([, id]) => id).sort());
  const before = of("hook").filter((record) => record.receipt < turnOf("reload-first").receipt);
  assert.deepEqual(before.filter((record) => record.receipt > restarts.idle.receipt || hostOf(record) !== daemons[0]), [], "no hook ran on the replacement");
  assert.deepEqual([state("bound", 1), state("bound", 2), state("bound", 3)], [[daemon(0), ISSUE_A, false], [daemon(0), ISSUE_B, false], [daemon(0), MAIN, false]]);
  assert.deepEqual([state("restarted", 1), state("restarted", 2), state("restarted", 3)], [[daemon(0), ISSUE_A, true], [daemon(0), ISSUE_B, true], [daemon(0), MAIN, true]]);
});

check("A reloaded thread's first turn, begun by turn/start with no thread/resume, published SessionStart with source `resume` before its prompt, and its first model request carried the message", () => {
  const resume = one("thread.resume");
  assert.deepEqual([resume.name, resume.error], ["resumed", null]);
  assert(resume.receipt > turnOf("elsewhere-first").receipt, "no client had resumed any thread yet");
  for (const [name, issue, worktree] of [["reload", 1, ISSUE_A], ["elsewhere", 2, ISSUE_B]]) {
    const hooks = turnHooks(name, `${name}-first`);
    assert.deepEqual(namesOf(hooks), ["SessionStart", "UserPromptSubmit", "Stop"]);
    assert(hooks.every((hook) => hostOf(hook) === daemons[1]));
    told(name, hooks[0], `${name}-first`, issue, worktree);
  }
});

check("The message bound nothing and changed no run: the session was listed unbound beside its orphaned run", () => {
  assert.deepEqual(runOn("told", 1), runOn("restarted", 1));
  assert.deepEqual(view("told").filter((run) => run.issueId === null).map((run) => [run.id, run.workingDirectory, run.orphaned]), [[`codex-session:${threads.reload}`, ISSUE_A, false]]);
});

check("The session's next turn published no SessionStart and added no second message", () => {
  assert.deepEqual(namesOf(turnHooks("reload", "reload-second")), ["UserPromptSubmit", "Stop"]);
  for (const request of requests("reload-second")) assert.deepEqual(request.messages.map((message) => message.turn), [false]);
});

check("`dashpot work start` as the message names it recovered the run at its own Worktree and from another, under the replacement daemon", () => {
  recovered("reload-recover", 1, "already working on fixture-1; run restarted");
  assert.deepEqual(state("recovered", 1), [daemon(1), ISSUE_A, false]);
  recovered("elsewhere-first", 2, `switched from fixture-2 at ${ISSUE_B} to fixture-2 at ${ISSUE_C} (I_fixture_2)`);
  assert.deepEqual(state("recovered-elsewhere", 2), [daemon(1), ISSUE_C, false]);
});

check("A thread a client resumed first published the same one SessionStart and got the same message", () => {
  const hooks = turnHooks("resumed", "resumed-first");
  assert.deepEqual(namesOf(hooks), ["SessionStart", "UserPromptSubmit", "Stop"]);
  told("resumed", hooks[0], "resumed-first", 3, MAIN);
});

check("A thread that held no Issue published the same SessionStart and was told nothing", () => {
  const hooks = turnHooks("unbound", "unbound-first");
  assert.deepEqual([namesOf(hooks), hooks[0].payload.source, hooks[0].publisher.stdout], [["SessionStart", "UserPromptSubmit", "Stop"], "resume", ""]);
  for (const request of requests("unbound-first")) assert.deepEqual(request.messages, []);
});

check("A turn cut off by a 2 s grace was continued by the replacement with no client connected; it published SessionStart `resume` and no UserPromptSubmit, its first model request carried the message, and `work start` recovered the run", () => {
  assert.deepEqual(state("cut-bound", 4), [daemon(1), ISSUE_A, false]);
  assert.equal(one("model.cut").thread, threads.cut);
  assert.match(restarts.cut.stderr, /"event":"shutdown_forced"/);
  assert(restarts.cut.ms >= 2000);
  assert.deepEqual(hooksOf("cut", turnOf("hold").receipt).filter((hook) => hostOf(hook) === daemons[1]).map((hook) => hook.event), ["UserPromptSubmit"], "the cut turn ended with no hook");
  assert.equal(of("client.connect").filter((record) => record.receipt > one("model.cut").receipt).length, 0);
  assert.equal(of("turn.start").at(-1).label, "hold");
  const end = one("dashpot.view", (record) => record.label === "cut-recovered").receipt;
  const hooks = hooksOf("cut", one("model.cut").receipt, end);
  assert.deepEqual(namesOf(hooks), ["SessionStart", "Stop"]);
  assert(hooks.every((hook) => hostOf(hook) === daemons[2]));
  told("cut", hooks[0], "continued", 4, ISSUE_A);
  recovered("continued", 4, "already working on fixture-4; run restarted");
  assert.deepEqual(state("cut-recovered", 4), [daemon(2), ISSUE_A, false]);
});

if (drifted.length) console.log(`Changed since the run: ${drifted.join(", ")}`);
for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`Verified ${checks.length} claims in ${path.basename(tracePath)}`);
