// Independent verifier for the Claude Code 1014 trace. Checks which hook spoke,
// which model request carried the message and what the sessions then did,
// without importing the runner or Dashpot.
//
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const strict = process.argv.includes("--strict");
const [tracePath] = process.argv.slice(2).filter((argument) => argument !== "--strict");
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind) => records.filter((record) => record.kind === kind);
const only = (found, what) => { assert.equal(found.length, 1, `exactly one ${what}`); return found[0]; };
const checks = [];
const check = (claim, test) => { test(); checks.push(claim); };

const environment = records[0];
assert.equal(environment.kind, "environment");
assert.equal(environment.version, "2.1.358 (Claude Code)");
records.forEach((record, index) => assert.equal(record.receipt, index + 1));
only(of("completed"), "completed run");
assert.equal(of("run.failed").length + of("server.error").length, 0);
const stopped = records.at(-1);
assert.equal(stopped.kind, "stopped");
assert.deepEqual(stopped.sourceSHA256, environment.sourceSHA256, "no source changed during the run");
// A source changed since the run is reported, and fails only under --strict.
const digest = (file) => { try { return createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"); } catch { return null; } };
const drifted = Object.entries(environment.sourceSHA256).filter(([file, recorded]) => digest(file) !== recorded).map(([file]) => file);
if (drifted.length) console.log(`note - sources changed since the run: ${drifted.join(", ")}`);
assert(!(strict && drifted.length), `sources differ from the run's: ${drifted.join(", ")}`);

const MAIN = "$ROOT/repository";
const A = "$ROOT/repository.worktrees/a";
const B = "$ROOT/repository.worktrees/b";
const C = "$ROOT/repository.worktrees/c";
const requests = (label) => { const found = of("model.request").filter((record) => record.label === label); assert(found.length, `${label}: the model was asked`); return found; };
const hooks = (name, event) => of("hook").filter((record) => record.payload.session_id === `<${name}>` && record.event === event && !record.payload.agent_id);
// What a hook run said to the session's agent, if anything.
const said = (hook) => hook.publisher.stdout ? JSON.parse(hook.publisher.stdout).hookSpecificOutput.additionalContext : null;
const ORPHANED = "Dashpot: this Agent Session's Issue work is orphaned: the Claude Code process that ran it is gone, as after a crash.";
const runs = (label) => { const found = only(of("observation").filter((record) => record.label === label), `observation ${label}`); assert.equal(found.status, 0); return Object.fromEntries(found.runs.map((run) => [run.issueId.replace("I_fixture_", ""), [run.orphaned, run.workingDirectory]])); };

check("every hook reached Dashpot's publisher and exited 0, and no fixture process was left", () => {
  for (const record of of("hook")) assert.deepEqual([record.publisher.status, record.publisher.stderr], [0, ""], record.event);
  assert(of("model.request").every((record) => !record.missing));
  assert.equal(stopped.remaining, 0);
});

check("a session killed at its run's Worktree and resumed at another said nothing at SessionStart, and its first prompt's hook told it", () => {
  assert.deepEqual([runs("bound")[1], runs("killed")[1]], [[false, A], [true, A]]);
  assert.deepEqual(hooks("elsewhere", "SessionStart").map((hook) => [hook.payload.cwd, hook.payload.source, said(hook)]), [[A, "startup", null], [B, "resume", null], [B, "resume", null]]);
  const spoke = hooks("elsewhere", "UserPromptSubmit").map((hook) => [hook.payload.cwd, said(hook)?.startsWith(ORPHANED) ?? false]);
  // Bound; first and second after one restart; recover and after, after another.
  assert.deepEqual(spoke, [[A, false], [B, true], [B, false], [B, true], [B, false]]);
  const text = said(hooks("elsewhere", "UserPromptSubmit")[1]);
  assert(text.includes(` at ${A}, is still listed`) && text.includes("'dashpot work start issue-1'") && !/Title of fixture Issue/.test(text));
});

check("the turn's first model request carried the message, and the next turn added no second one", () => {
  const text = said(hooks("elsewhere", "UserPromptSubmit")[1]);
  const [first] = requests("elsewhere-first");
  assert.equal(first.notices.length, 1);
  assert(first.notices[0].text.includes(text));
  for (const request of requests("elsewhere-second")) assert.equal(request.notices.length, 1);
});

check("nothing was bound or changed until the command the message names was run, which took the work up at the Worktree the session was in", () => {
  assert.deepEqual(runs("told")[1], [true, A]);
  const [told, started, shown] = requests("elsewhere-recover");
  assert.equal(told.notices.length, 2);
  assert.equal(told.call.input.command, "dashpot work start issue-1");
  assert(started.results[0].startsWith(`switched from issue-1 at ${A} to issue-1 at ${B}`), started.results[0]);
  assert(shown.results.at(-1).includes("issue-1"));
  assert.deepEqual(runs("recovered")[1], [false, B]);
});

check("a resumed session that held no Issue was told nothing", () => {
  const heard = [...hooks("unbound", "SessionStart"), ...hooks("unbound", "UserPromptSubmit")];
  assert.equal(heard.length, 4);
  for (const hook of heard) assert.equal(said(hook), null);
  for (const request of requests("unbound-first")) assert.deepEqual(request.notices, []);
});

check("a background session's replacement process reported the directory it was dispatched from, then the session's first prompt continued the run where it was, and it was never told to start work", () => {
  const { killed, pid } = only(of("background.replaced"), "replacement");
  assert(pid && pid !== killed);
  assert.equal(only(of("background"), "background process").pid, killed);
  const [dispatched, replaced, ...more] = hooks("background", "SessionStart");
  assert.equal(more.length, 0);
  assert.deepEqual([dispatched.host, replaced.host], [killed, pid]);
  assert.deepEqual([dispatched.payload.cwd, replaced.payload.cwd, replaced.payload.source], [MAIN, MAIN, "resume"]);
  assert.deepEqual([runs("background-bound")[2], runs("background-replaced")[2], runs("background-continued")[2]], [[false, C], [true, C], [false, C]]);
  const prompts = hooks("background", "UserPromptSubmit").filter((hook) => hook.receipt > replaced.receipt);
  assert.deepEqual(prompts.map((hook) => hook.payload.cwd), [C, C]);
  assert(said(prompts[0]).startsWith("Dashpot: this Agent Session still holds Issue work on issue-2"));
  assert.equal(said(prompts[1]), null);
  assert(of("hook").filter((hook) => hook.payload.session_id === "<background>").every((hook) => !said(hook)?.includes("orphaned")));
});

check("every hook of a session is under its name", () => {
  assert(of("hook").every((hook) => /^<(elsewhere|unbound|background)>$/.test(hook.payload.session_id)));
});

for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`Verified ${checks.length} claims in ${path.basename(tracePath)}`);
