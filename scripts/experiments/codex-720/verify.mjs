// Independent verifier for a Codex 720 goal-turn trace: checks the recorded
// hooks, stored records, turns and Dashpot's views against what ADR 0226 and
// the harness reference say, without importing the runner or Dashpot.
//
//   node verify.mjs <trace.jsonl> [expected version] [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const strict = process.argv.includes("--strict");
const [tracePath, expectedVersion = "0.180.0"] = process.argv.slice(2).filter((argument) => argument !== "--strict");
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind, test = () => true) => records.filter((record) => record.kind === kind && test(record));
const check = (claim, test) => { test(); console.log(`ok - ${claim}`); };

const environment = records[0];
assert.equal(environment.version, `codex-cli ${expectedVersion}`);
const digest = (file) => existsSync(file) ? createHash("sha256").update(readFileSync(file)).digest("hex") : null;
// The experiment's own files change only with a new trace. Dashpot's keep
// changing after it, which fails only under --strict.
const drifted = [];
for (const [file, recorded] of Object.entries(environment.sourceSHA256)) {
  if (!file.includes("/")) assert.equal(digest(path.join(here, file)), recorded, `${file} matches the hash the run recorded`);
  else if (digest(path.join(checkout, file)) !== recorded) drifted.push(file);
}
assert(!(strict && drifted.length), `Dashpot sources differ from the run's: ${drifted.join(", ")}`);
if (drifted.length) console.log(`note - changed since the run: ${drifted.join(", ")}`);
assert.equal(records.at(-1).kind, "summary", "the run completed");
assert.deepEqual(of("server.error"), []);

const hooks = (thread, test = () => true) => of("hook", (record) => record.thread === thread && test(record));
const own = (record) => !record.payload.agent_id;
const goalTurns = (thread) => [...new Set(of("model.request", (record) => record.thread === thread && record.trigger === "goal").map((record) => record.turn))];
const views = (label) => {
  const [view] = of("dashpot.view", (record) => record.label === label);
  const { thread } = of("thread.start", (record) => record.name === label.split(":")[0])[0];
  return view.runs.find((run) => run.processOrSession.startsWith(thread)).state;
};

check("every hook ran and its publisher succeeded", () => assert(of("hook").every((record) => record.publisher.status === 0 && !record.publisher.stderr)));
check("a goal turn publishes no UserPromptSubmit", () => {
  for (const thread of ["goal", "error", "interrupt"]) for (const turn of goalTurns(thread)) {
    assert(!hooks(thread, (record) => record.event === "UserPromptSubmit" && record.payload.turn_id === turn).length);
  }
  assert.equal(goalTurns("goal").length, 3);
});
check("PostModelRequest runs once a model request, and names its thread and turn", () => {
  for (const request of of("model.request")) {
    const sibling = of("model.request", (record) => record.turn === request.turn).length;
    const ran = of("hook", (record) => record.event === "PostModelRequest" && record.payload.turn_id === request.turn);
    assert.equal(ran.length, sibling);
    for (const { payload } of ran) {
      assert.equal(payload.kind, "sampling");
      assert.equal(payload.thread_id === payload.session_id, request.thread !== "child");
      assert.equal(Boolean(payload.agent_id), request.thread === "child");
    }
  }
});
check("the first completed request of a goal turn makes the session running", () => {
  for (const thread of ["goal", "error", "interrupt"]) for (const turn of goalTurns(thread)) {
    const [first] = hooks(thread, (record) => record.event === "PostModelRequest" && record.payload.turn_id === turn);
    assert.equal(first.record.state, "running");
    assert.equal(first.record.reportedTurnId, turn);
    assert(first.record.turnStartedAt);
  }
  assert.equal(views("goal: after the prompt"), "waiting");
  assert.equal(views("goal: during the first goal turn"), "running");
});
check("a goal turn's Stop comes after its reports, and ends it", () => {
  for (const turn of goalTurns("goal")) {
    const ran = hooks("goal", (record) => own(record) && record.payload.turn_id === turn);
    assert.equal(ran.at(-1).event, "Stop");
    assert.equal(ran.at(-1).record.turnStartedAt, null);
  }
  assert.equal(views("goal: after the goal"), "waiting");
});
check("a goal turn whose request fails publishes no Stop, and its report ends it", () => {
  const [turn] = goalTurns("error");
  const ran = hooks("error", (record) => record.payload.turn_id === turn);
  assert(!ran.some((record) => record.event === "Stop" || record.event === "Interrupt"));
  assert.deepEqual([ran.at(-1).event, ran.at(-1).payload.status, ran.at(-1).record.state], ["PostModelRequest", "failed", "waiting"]);
  assert.equal(views("error: after the failed turn"), "waiting");
});
check("an interrupted goal turn publishes Interrupt, which ends it", () => {
  const [turn] = goalTurns("interrupt");
  assert.equal(views("interrupt: during the goal turn"), "running");
  const last = hooks("interrupt", (record) => record.payload.turn_id === turn).at(-1);
  assert.deepEqual([last.event, last.record.state], ["Interrupt", "waiting"]);
  assert.equal(views("interrupt: after the interrupt"), "waiting");
});
const middle = (values) => values.sort((a, b) => a - b)[Math.floor(values.length / 2)];
const spent = (test) => middle(of("hook", (record) => record.event === "PostModelRequest" && test(record)).map((record) => record.publisher.ms));
const turnOf = (record) => of("hook", (other) => other.event === "PostModelRequest" && other.payload.turn_id === record.payload.turn_id);
const writes = (record) => own(record) && (record.payload.status === "failed" || (record.record.reportedTurnId === record.payload.turn_id && turnOf(record)[0] === record));
check("a request that changes nothing costs a fraction of one that does", () => {
  const [quiet, full] = [spent((record) => !writes(record)), spent(writes)];
  console.log(`note - median publisher run: ${quiet} ms where nothing changes, ${full} ms where the turn does`);
  assert(quiet * 3 < full);
});
