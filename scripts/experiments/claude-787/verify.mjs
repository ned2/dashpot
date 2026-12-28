// Independent verifier for a Claude Code 787 late-hook trace. Checks the
// recorded hooks, shells, Dashpot's own view and Cleanup's obstacles against
// the claims the spike makes, without importing the runner or Dashpot.
//
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const checkout = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const argv = process.argv.slice(2);
const strict = argv.includes("--strict");
const [tracePath] = argv.filter((argument) => !argument.startsWith("--"));
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind, predicate = () => true) => records.filter((record) => record.kind === kind && predicate(record));
const one = (kind, predicate = () => true) => {
  const found = of(kind, predicate);
  assert.equal(found.length, 1, `exactly one ${kind} record, not ${found.length}`);
  return found[0];
};
const checks = [];
const check = (claim, test) => { try { test(); } catch (error) { error.message = `${claim}: ${error.message}`; throw error; } checks.push(claim); };

// The trace names the exact sources that produced it, this file included.
const environment = records[0];
assert.equal(environment.kind, "environment");
const changed = Object.entries(environment.sourceSHA256)
  .filter(([file, digest]) => !existsSync(path.join(checkout, file)) || createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex") !== digest)
  .map(([file]) => file);
const experiment = changed.filter((file) => file.startsWith("scripts/"));
assert.deepEqual(experiment, [], "the runner, wrapper, helpers and verifier are the ones the run recorded");
assert(!(strict && changed.length), `Dashpot sources changed since this trace was recorded: ${changed.join(", ")}`);
if (changed.length) console.log(`note - Dashpot sources changed since this trace was recorded: ${changed.join(", ")}`);

const names = ["a-sdk-interrupt", "a-sdk-failure", "a-terminal-interrupt", "a-sdk-twice", "a-terminal-queued", "b-terminal-interrupt", "b-terminal-failure",
  "b-sdk-interrupt", "b-terminal-subagent", "c-later-turn", "c-same-turn", "c-fails-twice", "c-messaged", "d-sdk-interrupt", "d-sdk-failure", "d-terminal-interrupt",
  "d-terminal-queued", "notified"];
// One scenario: its records from the client's first hook to its exit.
const scenario = (name) => {
  const start = one("scenario", (record) => record.scenario === name);
  const exited = one("observation", (record) => record.scenario === name && record.label === "exited");
  const within = records.filter((record) => record.receipt > start.receipt && record.receipt < exited.receipt);
  const hooks = (event, child = false) => within.filter((record) => record.kind === "hook" && record.event === event && Boolean(record.payload.agent_id) === child);
  const view = (label) => {
    const found = within.filter((record) => record.kind === "observation" && record.label === label);
    assert.equal(found.length, 1, `one observation ${name}/${label}`);
    return found[0];
  };
  return {
    name, session: start.session, hooks, view, exited,
    late: () => { const found = within.filter((record) => record.kind === "hook" && record.delayed > 0); assert.equal(found.length, 1, `${name}: one delayed hook`); return found[0]; },
    // Each session Dashpot shows: its state and the Worktree it is at.
    runs: (label) => view(label).runs.map((run) => [run.session.split(" ")[0], run.state, run.at]),
    kinds: (label) => [...new Set(view(label).obstacles.map((obstacle) => obstacle.kind))].sort(),
    shell: (label, phase) => within.filter((record) => record.kind === "command" && record.label === label && record.phase === phase),
    has: (label) => within.some((record) => record.kind === "observation" && record.label === label),
  };
};
const promptOf = (record) => record.payload.prompt_id;
const kindOf = (name) => (name.includes("failure") ? "StopFailure" : "Interrupt");

check("The hooks were subscribed as `dashpot integrate claude-code` subscribes them, with its 10 s timeout; Dashpot's real publisher accepted every one, every scenario ran to its end, and nothing of the fixture was left running", () => {
  assert.equal(environment.version, "2.1.358 (Claude Code)");
  assert.equal(environment.subscriptions.timeout, 10);
  assert.equal(environment.flags.DISABLE_AUTOUPDATER, "1");
  assert(of("hook").length > 0 && of("hook").every((record) => record.publisher.status === 0));
  assert.deepEqual(of("server.error"), []);
  assert.deepEqual(of("scenario.failed"), []);
  assert(of("model.request").every((record) => record.available !== false), "every scripted tool was offered");
  assert.deepEqual(of("scenario").map((record) => record.scenario), names);
  assert.deepEqual(of("scenario.end").map((record) => record.scenario), names);
  one("complete");
  assert.deepEqual(one("cleanup.remaining").pids, []);
});

check("Each delayed hook ran to its end and stored its event 7 to 10 s after it started, and Claude Code waited for none: later events of the same client were stored before it", () => {
  for (const name of names.filter((entry) => !["c-fails-twice", "c-messaged", "notified"].includes(entry))) {
    const run = scenario(name);
    const late = run.late();
    const took = late.publishedAt - late.startedAt;
    assert(took >= 7000 && took < 10000, `${name}: ${took} ms`);
    const overtaking = [...run.hooks("UserPromptSubmit"), ...run.hooks("SessionStart"), ...run.hooks("PostToolUse"), ...run.hooks("SubagentStart", true)]
      .filter((record) => record.startedAt > late.startedAt - 100 && record.publishedAt < late.publishingAt);
    assert(overtaking.length > 0, name);
  }
});

check("No payload carries a time or says which run of a sub-agent it is of. A late event names its own turn's prompt, and the `cwd` that turn had", () => {
  const known = new Set(["session_id", "transcript_path", "cwd", "prompt_id", "permission_mode", "agent_id", "agent_type", "effort", "model", "context_window",
    "hook_event_name", "source", "reason", "via", "error", "last_assistant_message"]);
  const ends = of("hook", (record) => ["Interrupt", "StopFailure"].includes(record.event));
  assert(ends.length > names.length - 3);
  for (const record of ends) assert.deepEqual(record.payloadKeys.filter((key) => !known.has(key)), []);
  for (const name of ["a-sdk-interrupt", "a-sdk-failure", "a-terminal-interrupt", "a-sdk-twice", "a-terminal-queued", "b-terminal-interrupt", "b-terminal-failure",
    "b-sdk-interrupt", "b-terminal-subagent", "d-sdk-interrupt", "d-sdk-failure", "d-terminal-interrupt", "d-terminal-queued"]) {
    const run = scenario(name);
    const [first] = run.hooks("UserPromptSubmit");
    assert.equal(promptOf(run.late()), promptOf(first), name);
    assert.equal(run.late().payload.cwd, "$ROOT/repository", name);
  }
});

check("a. A second turn stopped and a third worked before the first turn's `Interrupt` or `StopFailure` was stored, from an SDK client and in a terminal; the session goes on reading running, with its turn clock, until the third turn's `Stop`", () => {
  for (const name of ["a-sdk-interrupt", "a-sdk-failure", "a-terminal-interrupt"]) {
    const run = scenario(name);
    const late = run.late();
    assert.equal(late.event, kindOf(name));
    const [first, second, third] = run.hooks("UserPromptSubmit");
    assert.equal(new Set([first, second, third].map(promptOf)).size, 3);
    const [stopped, done] = run.hooks("Stop");
    assert.deepEqual([promptOf(stopped), promptOf(done)], [promptOf(second), promptOf(third)]);
    assert(stopped.publishedAt < third.startedAt && third.publishedAt < late.publishingAt && late.publishedAt < done.startedAt, name);
    for (const label of ["before", "after"]) {
      assert.deepEqual(run.runs(label), [[run.session, "running", "main"]], `${name} ${label}`);
      assert.equal(run.view(label).runs[0].turn, true);
    }
    assert.deepEqual(run.runs("stopped"), [[run.session, "waiting", "main"]]);
  }
});

check("a. With two turns interrupted one after the other, the first one's late `Interrupt` leaves the third turn running", () => {
  const run = scenario("a-sdk-twice");
  const [first, second, third] = run.hooks("UserPromptSubmit");
  assert.deepEqual(run.hooks("Interrupt").map(promptOf), [promptOf(second), promptOf(first)]);
  assert.equal(promptOf(run.hooks("Stop")[0]), promptOf(third));
  assert.deepEqual([run.runs("after"), run.runs("stopped")], [[[run.session, "running", "main"]], [[run.session, "waiting", "main"]]]);
});

check("a. A prompt queued in a terminal behind the turn Esc ended is named first by its own `Stop`; the turn after it works on when the first turn's late `Interrupt` is stored", () => {
  const run = scenario("a-terminal-queued");
  const late = run.late();
  const [first, queued, third] = run.hooks("UserPromptSubmit");
  const [stopped, done] = run.hooks("Stop");
  assert.deepEqual([promptOf(queued), promptOf(late)], [promptOf(first), promptOf(first)]);
  assert.equal(new Set([first, stopped, third].map(promptOf)).size, 3);
  assert.equal(promptOf(done), promptOf(third));
  assert(stopped.publishedAt < third.startedAt && third.publishedAt < late.publishingAt && late.publishedAt < done.startedAt);
  for (const label of ["before", "after"]) {
    assert.deepEqual(run.runs(label), [[run.session, "running", "main"]], label);
    assert.equal(run.view(label).runs[0].turn, true);
  }
  assert.deepEqual(run.runs("stopped"), [[run.session, "waiting", "main"]]);
});

check("b. `/clear` ended the conversation and began another before the cut-short turn's event was stored, from a terminal and an SDK client; only the new conversation is listed, then and after its next turn", () => {
  for (const name of ["b-terminal-interrupt", "b-terminal-failure", "b-sdk-interrupt", "b-terminal-subagent"]) {
    const run = scenario(name);
    const late = run.late();
    assert.equal(late.event, kindOf(name));
    const [end] = run.hooks("SessionEnd").filter((record) => record.payload.reason === "clear");
    const [start] = run.hooks("SessionStart");
    assert.deepEqual([late.payload.session_id, end.payload.session_id], [run.session, run.session]);
    assert.notEqual(start.payload.session_id, run.session);
    assert(end.publishedAt < start.startedAt && start.publishedAt < late.publishingAt, name);
    const state = name === "b-terminal-subagent" ? "running" : "waiting";
    for (const label of ["before", "after", "later"]) assert.deepEqual(run.runs(label), [[start.payload.session_id, state, "main"]], `${name} ${label}`);
  }
});

check("b. A background sub-agent the cleared conversation left working stays listed on the new one, and blocks a Cleanup of the linked Worktree", () => {
  const run = scenario("b-terminal-subagent");
  for (const label of ["before", "after", "later"]) assert(run.kinds(label).includes("sub-agent"), label);
});

check("c. Claude Code does not wait for a sub-agent's `StopFailure`: the turn its failure woke resumed it with `SendMessage` before the event was stored. The late event names the prompt of the sub-agent's first start, the resumed one's events that of its second, and the sub-agent stays listed and blocking until its `SubagentStop`", () => {
  const run = scenario("c-later-turn");
  const late = run.late();
  const [first, second] = run.hooks("SubagentStart", true);
  const [stop] = run.hooks("SubagentStop", true);
  assert.equal(new Set([late, first, second, stop].map((record) => record.payload.agent_id)).size, 1);
  assert.notEqual(promptOf(first), promptOf(second));
  assert.deepEqual([promptOf(late), promptOf(stop)], [promptOf(first), promptOf(second)]);
  assert(second.publishedAt < late.publishingAt && late.publishedAt < stop.startedAt);
  for (const label of ["before", "after-commanding", "after-thinking"]) {
    assert.deepEqual(run.runs(label), [[run.session, "running", "main"]], label);
    assert(run.kinds(label).includes("sub-agent"), label);
  }
  assert.deepEqual([run.runs("stopped"), run.kinds("stopped")], [[[run.session, "waiting", "main"]], []]);
});

check("c. The `process` obstacle covers a sub-agent only while its command runs in the Worktree: between its command and its answer nothing but the `sub-agent` one did", () => {
  const run = scenario("c-later-turn");
  assert.deepEqual([run.kinds("after-commanding"), run.kinds("after-thinking")], [["process", "sub-agent"], ["sub-agent"]]);
});

check("c. A sub-agent resumed in the very turn it failed in starts and ends under one prompt, so its late `StopFailure` cannot be told from a current one: it is no longer listed while it works, and once its command has ended nothing blocks a Cleanup of the linked Worktree", () => {
  const run = scenario("c-same-turn");
  const late = run.late();
  const starts = run.hooks("SubagentStart", true);
  const [stop] = run.hooks("SubagentStop", true);
  assert.equal(starts.length, 2);
  assert.equal(new Set([late, stop, ...starts].map(promptOf)).size, 1);
  assert(starts[1].publishedAt < late.publishingAt && late.publishedAt < stop.startedAt);
  assert.deepEqual([run.kinds("before"), run.kinds("after-commanding"), run.kinds("after-thinking")], [["process", "sub-agent"], ["process"], []]);
  assert.deepEqual(run.runs("after-thinking"), [[run.session, "waiting", "main"]]);
});

check("c. A resumed sub-agent that fails again names the prompt of its second start, and is listed no longer", () => {
  const run = scenario("c-fails-twice");
  const starts = run.hooks("SubagentStart", true);
  const failures = run.hooks("StopFailure", true);
  assert.deepEqual([starts.length, failures.length], [2, 2]);
  assert.deepEqual(failures.map(promptOf), starts.map(promptOf));
  assert.notEqual(promptOf(starts[0]), promptOf(starts[1]));
  assert.deepEqual([run.runs("stopped"), run.kinds("stopped")], [[[run.session, "waiting", "main"]], []]);
});

check("c. A sub-agent sent a message in a later turn while it works publishes no second start, and its `StopFailure` then names the later turn's prompt, not its start's; it is listed no longer", () => {
  const run = scenario("c-messaged");
  const [start, ...more] = run.hooks("SubagentStart", true);
  assert.deepEqual(more, []);
  const [failure] = run.hooks("StopFailure", true);
  const [, sent] = run.hooks("UserPromptSubmit");
  assert.notEqual(promptOf(failure), promptOf(start));
  assert.equal(promptOf(failure), promptOf(sent));
  assert.deepEqual([run.runs("stopped"), run.kinds("stopped")], [[[run.session, "waiting", "main"]], []]);
});

check("d. The next turn moved the session to the linked Worktree with `EnterWorktree` before the turn before it was stored as ended, from an SDK client and in a terminal. The late event names the main Worktree, and the session stays at the linked one, whose Cleanup it blocks", () => {
  for (const name of ["d-sdk-interrupt", "d-sdk-failure", "d-terminal-interrupt", "d-terminal-queued"]) {
    const run = scenario(name);
    const late = run.late();
    assert.equal(late.event, kindOf(name));
    const [moved] = run.hooks("PostToolUse");
    assert.deepEqual([late.payload.cwd, moved.payload.cwd], ["$ROOT/repository", "$ROOT/sibling"]);
    assert(moved.publishedAt < late.publishingAt && late.publishedAt < run.hooks("Stop")[0].startedAt, name);
    for (const label of ["before", "after-commanding", "after-thinking"]) {
      assert.deepEqual(run.runs(label), [[run.session, "running", "sibling"]], `${name} ${label}`);
      assert(run.kinds(label).includes("agent-session"), `${name} ${label}`);
    }
    assert.deepEqual(run.runs("stopped"), [[run.session, "waiting", "sibling"]]);
  }
});

check("d. The `process` obstacle covers the linked Worktree too while the session is there, whether or not a command of its runs", () => {
  for (const name of ["d-sdk-interrupt", "d-sdk-failure", "d-terminal-interrupt", "d-terminal-queued"]) {
    const run = scenario(name);
    for (const label of ["after-commanding", "after-thinking"]) assert(run.kinds(label).includes("process"), `${name} ${label}`);
  }
});

check("d. A prompt queued in a terminal behind the turn Esc ended runs under a prompt no `UserPromptSubmit` named, and its `EnterWorktree` is the first event to name it", () => {
  const run = scenario("d-terminal-queued");
  const prompts = run.hooks("UserPromptSubmit").map(promptOf);
  assert.deepEqual(prompts, [prompts[0], prompts[0]]);
  const [moved] = run.hooks("PostToolUse");
  assert(!prompts.includes(promptOf(moved)));
  assert.equal(promptOf(run.hooks("Stop")[0]), promptOf(moved));
  assert.equal(promptOf(run.late()), prompts[0]);
});

check("A turn told of a finished sub-agent while it works goes on under its own prompt, so its `Interrupt` names the prompt it began with and the session reads waiting", () => {
  const run = scenario("notified");
  const prompts = run.hooks("UserPromptSubmit").map(promptOf);
  assert.deepEqual(prompts, [prompts[0], prompts[0]]);
  assert.equal(promptOf(run.hooks("Interrupt")[0]), prompts[0]);
  assert.deepEqual([run.runs("working"), run.runs("interrupted")], [[[run.session, "running", "main"]], [[run.session, "waiting", "main"]]]);
});

for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`Verified ${checks.length} claims against ${records.length} records.`);
