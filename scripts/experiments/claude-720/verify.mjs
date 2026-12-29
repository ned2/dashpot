// Independent verifier for a Claude Code 720 goal-continuation trace: checks the
// recorded hooks, mod reports, stored records and Dashpot's views against what
// ADR 0226 and the harness reference say, without importing the runner or Dashpot.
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
const [tracePath, expectedVersion = "2.1.358"] = process.argv.slice(2).filter((argument) => argument !== "--strict");
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind, test = () => true) => records.filter((record) => record.kind === kind && test(record));
const check = (claim, test) => { test(); console.log(`ok - ${claim}`); };

const environment = records[0];
assert.equal(environment.version, `${expectedVersion} (Claude Code)`);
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

const hooks = (scenario, ...events) => of("hook", (record) => record.scenario === scenario && events.includes(record.event));
const views = (scenario, label) => of("dashpot.view", (record) => record.scenario === scenario && record.label === label)[0].states;
const scenarios = ["goal", "error", "interrupt", "interrupt-at-once"];

check("every publisher run succeeded", () => assert(of("hook").every((record) => record.publisher.status === 0 && !record.publisher.stderr)));
check("a continuation publishes no UserPromptSubmit, and its Stop names the prompt's id", () => {
  for (const scenario of scenarios) assert.equal(hooks(scenario, "UserPromptSubmit").length, 2);
  const prompt = hooks("goal", "UserPromptSubmit")[1].payload.prompt_id;
  assert.deepEqual(hooks("goal", "Stop").slice(1).map(({ payload }) => [payload.prompt_id, payload.stop_hook_active]), [[prompt, false], [prompt, true], [prompt, true]]);
});
check("the mod reports each continuation once, between the Stop before it and the next", () => {
  const order = hooks("goal", "Stop", "TurnContinued").slice(1);
  assert.deepEqual(order.map((record) => record.event), ["Stop", "TurnContinued", "Stop", "TurnContinued", "Stop"]);
  for (let index = 1; index < order.length; index++) assert(order[index - 1].publisher.endedAt <= order[index].publisher.startedAt);
  const [first, second] = hooks("goal", "TurnContinued");
  assert.equal(first.payload.turn_id, second.payload.turn_id);
  assert.equal(hooks("goal", "TurnCutShort").length, 0);
});
check("the report does not hold up the model's request", () => {
  for (const report of hooks("goal", "TurnContinued")) {
    assert(of("model.request", (record) => record.scenario === "goal" && record.goesOn).some((request) => Math.abs(request.receiptTime - report.publisher.startedAt) < 150));
  }
});
check("a continuation reads running, and waiting once it is over", () => {
  for (const report of hooks("goal", "TurnContinued")) assert.equal(report.record.state, "running");
  for (const stop of hooks("goal", "Stop")) assert.equal(stop.record.state, "waiting");
  assert.deepEqual(views("goal", "after the prompt"), ["waiting"]);
  assert.deepEqual(views("goal", "during the first continuation"), ["running"]);
  assert.deepEqual(views("goal", "after the goal's turn"), ["waiting"]);
  assert.deepEqual(views("interrupt", "during the continuation"), ["running"]);
});
check("a continuation cut short is reported so, and its own hook ends it too", () => {
  for (const [scenario, end, label] of [["error", "StopFailure", "after the goal's turn"], ["interrupt", "Interrupt", "after the interrupt"], ["interrupt-at-once", "Interrupt", "after the interrupt"]]) {
    assert.equal(hooks(scenario, "TurnCutShort").length, 1);
    assert.equal(hooks(scenario, end).length, 1);
    assert.deepEqual(views(scenario, label), ["waiting"]);
  }
});
check("Esc as the first request reaches the model comes before any report of the continuation is stored", () => {
  assert.equal(hooks("interrupt-at-once", "TurnContinued").length, 0);
});
check("a prompt queued in the terminal runs as a turn of its own, which nothing announces", () => {
  const [first, second] = hooks("queued", "Stop");
  assert.notEqual(first.payload.prompt_id, second.payload.prompt_id);
  for (const prompt of hooks("queued", "UserPromptSubmit")) assert(prompt.publisher.endedAt < first.publisher.startedAt);
  assert.equal(hooks("queued", "TurnContinued").length, 0);
  assert.deepEqual(views("queued", "during the queued prompt's turn"), ["waiting"]);
});
