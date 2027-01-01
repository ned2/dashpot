// Independent verifier for the OpenCode 1014 trace. Checks which model request
// first carried Dashpot's message, what the session then did, and what was
// asked of Dashpot, without importing the runner or Dashpot.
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
assert.equal(environment.version, "opencode v2.7.0");
assert.equal(environment.installedMatchesSource, true);
records.forEach((record, index) => assert.equal(record.receipt, index + 1));
only(of("completed"), "completed run");
assert.equal(of("run.failed").length, 0);
const stopped = records.at(-1);
assert.equal(stopped.kind, "stopped");
assert.deepEqual(stopped.sourceSHA256, environment.sourceSHA256, "no source changed during the run");
// A source changed since the run is reported, and fails only under --strict.
const digest = (file) => { try { return createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"); } catch { return null; } };
const drifted = Object.entries(environment.sourceSHA256).filter(([file, recorded]) => digest(file) !== recorded).map(([file]) => file);
if (drifted.length) console.log(`note - sources changed since the run: ${drifted.join(", ")}`);
assert(!(strict && drifted.length), `sources differ from the run's: ${drifted.join(", ")}`);

// When the killed service was gone. The next one resumes the cut turns as it
// boots, before the runner has found it ready.
const killed = only(of("service.stop").filter((record) => record.label === "first"), "end of the first service");
const requests = (label) => { const found = of("model.request").filter((record) => record.label === label); assert(found.length, `${label}: the model was asked`); return found; };
const notices = (label) => requests(label).map((request) => request.notices.length);
const MAIN = "$ROOT/repository";
const TREES = { prompted: MAIN, cut: "$ROOT/repository.worktrees/a", brief: "$ROOT/repository.worktrees/b", queued: "$ROOT/repository.worktrees/c" };
const ISSUES = { prompted: 1, cut: 2, brief: 3, queued: 4 };
// The message, whole: from Dashpot and not from the user, naming the run and
// the command, with nothing of the Issue but its reference.
const tells = (notice, name) => {
  assert.equal(notice.role, "user");
  assert(notice.text.startsWith("This is an automatic message from Dashpot, not from the user. Dashpot: this Agent Session's Issue work is orphaned: the OpenCode process that ran it is gone, as after its server exits."), notice.text);
  assert(notice.text.includes(` at ${TREES[name]}, is still listed`));
  assert(notice.text.includes(`'dashpot work start issue-${ISSUES[name]}'`));
  assert(!/Title of fixture Issue/.test(notice.text));
};
const runs = (label) => { const found = only(of("observation").filter((record) => record.label === label), `observation ${label}`); assert.equal(found.status, 0); return Object.fromEntries(found.runs.map((run) => [run.issueId.replace("I_fixture_", ""), [run.orphaned, run.workingDirectory]])); };
const asked = (label) => only(of("helper.outcomes").filter((record) => record.label === label), `outcomes ${label}`).outcomes.filter((outcome) => outcome.request === "orphaned");

check("every directory and every service was the fixture's, and nothing of it was left", () => {
  const isolation = only(of("isolation"), "isolation record");
  assert.equal(isolation.service, null);
  assert(isolation.directories.length > 3 && isolation.directories.every((name) => name.startsWith("$ROOT/")));
  assert.deepEqual(of("service.start").map((record) => record.isolated), [true, true, true]);
  assert.equal(new Set(of("service.start").map((record) => record.pid)).size, 3);
  assert.equal(stopped.remaining, 0);
  assert(of("model.request").every((record) => !record.missing));
});

check("killing the server orphaned all four runs, and before that no request named Dashpot's message", () => {
  const held = (orphaned) => Object.fromEntries(Object.keys(ISSUES).map((name) => [String(ISSUES[name]), [orphaned, TREES[name]]]));
  assert.deepEqual(runs("working"), held(false));
  assert.deepEqual(runs("killed"), held(true));
  for (const request of of("model.request").filter((record) => record.receipt < killed.receipt)) assert.deepEqual(request.notices, []);
});

check("a resumed turn's first request lacked the message, the request after its first tool call carried it, and the command it names took the work up again in that turn", () => {
  const resumed = requests("cut-hold").filter((request) => request.receipt > killed.receipt);
  assert.deepEqual(resumed.map((request) => [request.step, request.notices.length]), [[1, 0], [2, 1], [3, 1], [4, 1]]);
  tells(resumed[1].notices[0], "cut");
  assert(resumed[1].notices[0].after > 0);
  assert.equal(resumed[1].command, "dashpot work start issue-2");
  assert.match(resumed[2].results.at(-1), /already working on issue-2; run restarted/);
  assert.equal(of("prompt").filter((record) => record.session === "cut" && record.receipt > killed.receipt).length, 0);
});

check("a resumed turn that made no tool call was not told, and no request was added for the message; its next prompt was told", () => {
  const resumed = requests("brief-hold").filter((request) => request.receipt > killed.receipt);
  assert.deepEqual(resumed.map((request) => [request.step, request.notices.length]), [[1, 0]]);
  assert.deepEqual(notices("brief-after"), [1]);
  tells(requests("brief-after")[0].notices[0], "brief");
});

check("an idle session's first prompt was told in its first request, which was its only one, and nothing was bound or changed", () => {
  assert.deepEqual(notices("prompted-first"), [1]);
  tells(requests("prompted-first")[0].notices[0], "prompted");
  assert.deepEqual([runs("resumed")[1], runs("told")[1]], [[true, MAIN], [true, MAIN]]);
});

check("the message was added once on a server: the next prompt's request, and those after `work start`, carried only the first", () => {
  const first = requests("prompted-first")[0].notices[0].text;
  for (const label of ["prompted-second", "prompted-recover", "prompted-after"]) for (const request of requests(label)) assert.deepEqual(request.notices.map((notice) => notice.text), [first], label);
  assert.match(requests("prompted-recover")[1].results.at(-1), /already working on issue-1; run restarted/);
  assert.deepEqual([runs("recovered")[1], runs("recovered")[2]], [[false, MAIN], [false, TREES.cut]]);
});

check("a session that held no Issue, and one made on the new server, were told nothing; the plugin asked about the first and not the second", () => {
  for (const label of ["unbound-after", "fresh-first"]) for (const request of requests(label)) assert.deepEqual(request.notices, [], label);
  const found = asked("second").filter((outcome) => outcome.time > killed.receiptTime);
  assert.deepEqual(found.map((outcome) => outcome.session).sort(), ["<brief>", "<cut>", "<prompted>", "<queued>", "<unbound>"]);
});

check("a queued prompt reached the model alone, in one request, and asked nothing; the next prompt was told", () => {
  assert.equal(only(of("prompt").filter((record) => record.label === "queued-first"), "queued prompt").delivery, "queue");
  assert.deepEqual([notices("queued-first"), notices("queued-second")], [[0], [1]]);
  tells(requests("queued-second")[0].notices[0], "queued");
  const next = only(of("prompt").filter((record) => record.label === "queued-second"), "prompt after the queued one");
  const question = only(asked("second").filter((outcome) => outcome.session === "<queued>" && outcome.time > killed.receiptTime), "question about `queued`");
  assert(question.time >= next.receiptTime);
});

check("no session was asked about on the server it began on, which all five took prompts on", () => {
  const begun = Object.keys(TREES).concat("unbound");
  for (const name of begun) assert(of("prompt").some((record) => record.session === name && record.receipt < killed.receipt), name);
  assert(only(of("helper.outcomes").filter((record) => record.label === "first"), "outcomes first").outcomes.length > 0);
  assert.deepEqual(asked("first"), []);
});

check("a third server told the session that was still orphaned again, once", () => {
  assert.deepEqual([notices("brief-third"), notices("brief-fourth")], [[2], [2]]);
  for (const notice of requests("brief-third")[0].notices) tells(notice, "brief");
  assert.equal(asked("third").length, asked("second").length + 1);
});

// How long a prompt took to reach the model. The first turn in a Worktree on
// each server took longer whether or not it was asked about, so those stand apart.
const wait = (label) => requests(label)[0].receiptTime - only(of("prompt").filter((record) => record.label === label), `prompt ${label}`).receiptTime;
const waits = (labels) => labels.map(wait).join(", ");
for (const claim of checks) console.log(`ok - ${claim}`);
console.log("prompt to first model request, in ms");
console.log(`  first turn in its Worktree on a server: asked ${waits(["prompted-first", "brief-third"])}; not asked ${waits(["prompted-bind", "cut-bind", "brief-bind", "queued-bind", "queued-first"])}`);
console.log(`  any other: asked ${waits(["brief-after", "unbound-after", "queued-second"])}; not asked ${waits(["unbound-before", "cut-hold", "brief-hold", "prompted-second", "prompted-recover", "prompted-after", "fresh-first", "brief-fourth"])}`);
console.log(`Verified ${checks.length} claims in ${path.basename(tracePath)}`);
