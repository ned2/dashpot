// Independent verifier for a Claude Code 879 queued-prompt trace: checks the
// recorded hooks, mod reports, stored records, the probe's events and Dashpot's
// views against what ADR 0231 and the harness reference say, without importing
// the runner or Dashpot.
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
  if (!file.startsWith("src/")) assert.equal(digest(path.join(here, file)), recorded, `${file} matches the hash the run recorded`);
  else if (digest(path.join(checkout, file)) !== recorded) drifted.push(file);
}
assert(!(strict && drifted.length), `Dashpot sources differ from the run's: ${drifted.join(", ")}`);
if (drifted.length) console.log(`note - changed since the run: ${drifted.join(", ")}`);
assert.equal(records.at(-1).kind, "summary", "the run completed");
assert.deepEqual(of("server.error"), []);

const hooks = (scenario, ...events) => of("hook", (record) => record.scenario === scenario && events.includes(record.event));
const probe = (scenario, event, phase = "begins") => of("mod", (record) => record.scenario === scenario && record.event === event && record.phase === phase && !record.agentId);
const view = (scenario, label) => of("dashpot.view", (record) => record.scenario === scenario && record.label === label)[0].states;
const prompts = (scenario) => of("model.request", (record) => record.scenario === scenario).map((record) => record.prompts);
const during = "during the queued prompt's turn";
const ownTurn = ["own-turn", "several", "interrupted", "interrupted-at-once", "failed", "behind-interrupt", "behind-error", "behind-queued", "after-goal"];
const cutShort = { interrupted: "Interrupt", "interrupted-at-once": "Interrupt", failed: "StopFailure" };
const before = { "behind-interrupt": "Interrupt", "behind-error": "StopFailure" };
// The queued prompt's turn is the last of its scenario.
const queuedTurn = (scenario) => probe(scenario, "turn.start").at(-1);

check("every publisher run succeeded", () => assert(of("hook").every((record) => record.publisher.status === 0 && !record.publisher.stderr)));
check("a prompt typed while a turn works publishes UserPromptSubmit then, under that turn's prompt_id", () => {
  for (const scenario of [...ownTurn, "taken-in"]) {
    const submitted = probe(scenario, "prompt.submit").filter((record) => record.turnId);
    assert.equal(submitted.length, ["several", "taken-in", "behind-queued"].includes(scenario) ? 2 : 1, scenario);
    for (const one of submitted) {
      const hook = probe(scenario, "UserPromptSubmit").find((record) => record.heard > one.heard);
      const end = probe(scenario, "turn.complete").find((record) => record.turnId === one.turnId);
      const ended = of("mod", (record) => record.scenario === scenario && ["Stop", "Interrupt", "StopFailure"].includes(record.event)
        && record.phase === "begins" && record.heard < end.heard).at(-1);
      assert.equal(hook.promptId, ended.promptId);
      const start = probe(scenario, "turn.start").find((record) => record.turnId === one.turnId);
      assert(start.heard < one.heard);
    }
  }
});
check("one not taken in runs as a turn of its own, under a new prompt_id, with no UserPromptSubmit", () => {
  for (const scenario of ownTurn) {
    const turn = queuedTurn(scenario);
    assert(probe(scenario, "prompt.submit").every((record) => record.turnId !== turn.turnId));
    assert(probe(scenario, "UserPromptSubmit").every((record) => record.heard < turn.heard));
    const end = hooks(scenario, "Stop", "Interrupt", "StopFailure").at(-1);
    assert(hooks(scenario, "UserPromptSubmit").every((record) => record.payload.prompt_id !== end.payload.prompt_id));
  }
});
check("two queued during the last answer run together, as one turn", () => {
  assert.equal(probe("several", "turn.start").length, 2);
  assert.deepEqual(prompts("several"), [["prompt-one"], ["prompt-two", "prompt-three"]]);
});
check("two queued while a command runs are taken in by the turn, which costs no report and changes nothing", () => {
  assert.equal(probe("taken-in", "turn.start").length, 1);
  assert.deepEqual(prompts("taken-in"), [["prompt-one"], ["prompt-two", "prompt-three"]]);
  assert.deepEqual(hooks("taken-in", "TurnContinued", "TurnCutShort"), []);
  const [first, ...queued] = hooks("taken-in", "UserPromptSubmit");
  for (const one of queued) assert.deepEqual([one.record.state, one.record.turnStartedAt], ["running", first.record.turnStartedAt]);
  assert.deepEqual(view("taken-in", "at the end"), ["waiting"]);
});
check("the mod reports a queued prompt's turn once, and it reads running", () => {
  for (const scenario of ownTurn.filter((one) => one !== "interrupted-at-once")) {
    const reports = hooks(scenario, "TurnContinued").filter((record) => record.payload.turn_id === queuedTurn(scenario).turnId);
    assert.equal(reports.length, 1, scenario);
    assert.equal(reports[0].record.state, "running", scenario);
    if (scenario !== "failed") assert.deepEqual(view(scenario, during), ["running"], scenario);
  }
});
check("every queued prompt's turn reads waiting once it is over", () => {
  for (const scenario of ownTurn) {
    assert.equal(hooks(scenario, "Stop", "Interrupt", "StopFailure").at(-1).record.state, "waiting", scenario);
    assert.deepEqual(view(scenario, "at the end"), ["waiting"], scenario);
  }
});
check("its report is stored before its Stop", () => {
  for (const scenario of ["own-turn", "several", "behind-interrupt", "behind-error", "after-goal"]) {
    assert(hooks(scenario, "TurnContinued").at(-1).publisher.endedAt <= hooks(scenario, "Stop").at(-1).publisher.startedAt, scenario);
    assert.deepEqual(hooks(scenario, "TurnCutShort"), []);
  }
});
check("one cut short publishes its own end, and the mod reports it too, after the turn's report", () => {
  for (const [scenario, end] of Object.entries(cutShort)) {
    assert.equal(hooks(scenario, end).length, 1);
    const [report] = hooks(scenario, "TurnCutShort");
    assert.equal(report.payload.turn_id, queuedTurn(scenario).turnId);
    assert.equal(report.record.state, "waiting");
    for (const begun of hooks(scenario, "TurnContinued")) assert(begun.publisher.endedAt <= report.publisher.startedAt);
  }
});
check("Esc as its first request reaches the model stops the report's helper too", () => {
  assert.deepEqual(hooks("interrupted-at-once", "TurnContinued"), []);
});
check("behind a turn cut short it begins while that turn's hooks run, and the report waits for them", () => {
  for (const [scenario, end] of Object.entries(before)) {
    const [begins] = probe(scenario, end);
    const [ends] = probe(scenario, end, "ends");
    const step = probe(scenario, "turn.step").find((record) => record.turnId === queuedTurn(scenario).turnId);
    assert(begins.heard < step.heard && step.heard < ends.heard, scenario);
    assert(hooks(scenario, end)[0].publisher.endedAt <= hooks(scenario, "TurnContinued")[0].publisher.startedAt, scenario);
  }
});
check("behind a queued prompt's own turn cut short, the next is reported after that end, its hooks' and the mod's", () => {
  const [, cut, last] = probe("behind-queued", "turn.start");
  const ending = hooks("behind-queued", "Interrupt")[0];
  const reports = hooks("behind-queued", "TurnContinued", "TurnCutShort").sort((one, other) => one.publisher.startedAt - other.publisher.startedAt);
  assert.deepEqual(reports.map((record) => [record.event, record.payload.turn_id]), [["TurnContinued", cut.turnId], ["TurnCutShort", cut.turnId], ["TurnContinued", last.turnId]]);
  const [begun, over, next] = reports;
  assert(begun.publisher.endedAt <= over.publisher.startedAt);
  assert(over.publisher.endedAt <= next.publisher.startedAt && ending.publisher.endedAt <= next.publisher.startedAt);
  // Claude Code waits for the mod's report of the end before it starts the next turn.
  assert(over.publisher.endedAt <= last.at);
  assert(next.publisher.endedAt <= hooks("behind-queued", "Stop").at(-1).publisher.startedAt);
});
check("a goal's continuation does not take a queued prompt in, and is reported apart", () => {
  const [, goal, queued] = probe("after-goal", "turn.start");
  assert.deepEqual(hooks("after-goal", "TurnContinued").map((record) => record.payload.turn_id), [goal.turnId, queued.turnId]);
  assert.deepEqual(prompts("after-goal").at(-1), ["prompt-two"]);
  assert(prompts("after-goal").slice(1, -1).every((asked) => asked.length === 0));
});
check("a Stop is over before the next turn starts", () => {
  for (const scenario of ["own-turn", "several", "interrupted", "failed", "after-goal"]) {
    const start = queuedTurn(scenario);
    const stop = probe(scenario, "Stop").findLast((record) => record.heard < start.heard);
    const over = probe(scenario, "Stop", "ends").findLast((record) => record.heard < start.heard);
    assert(over.heard > stop.heard);
  }
});
check("a background command's end publishes UserPromptSubmit as it wakes the session, and costs no report", () => {
  const [, woken] = probe("announced", "prompt.submit");
  assert.equal(woken.origin, "task-notification");
  assert(probe("announced", "UserPromptSubmit").some((record) => record.heard > woken.heard));
  assert.equal(probe("announced", "turn.start").length, 2);
  assert.deepEqual(hooks("announced", "TurnContinued", "TurnCutShort"), []);
});
check("/compact and /btw ask the model with no turn a mod hears", () => {
  const over = probe("announced", "turn.complete").at(-1);
  assert(of("model.request", (record) => record.scenario === "announced" && record.receipt > over.receipt).length >= 2);
  assert(prompts("announced").some((asked) => asked.includes("prompt-aside")));
  assert.equal(hooks("announced", "SessionStart").at(-1).payload.source, "compact");
  assert(["turn.start", "turn.step"].every((event) => probe("announced", event).every((record) => record.heard < over.heard)));
});
