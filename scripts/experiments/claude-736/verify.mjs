// Independent verifier for a Claude Code 736 cut-short turn trace. Checks the
// recorded hooks, shells and Dashpot's own view against the claims the spike
// makes for the measured releases, without importing the runner or Dashpot.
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

const session = Object.fromEntries(of("client").map((record) => [record.name, record.session]));
const hooks = (client, event, child = false) => of("hook", (record) => record.payload.session_id === session[client] && record.event === event && Boolean(record.payload.agent_id) === child);
// Each time a label was prompted: its records up to the client's next scenario.
const runsOf = (label) => of("prompt", (record) => record.label === label).map((prompt) => {
  const next = records.find((record) => record.kind === "prompt" && record.receipt > prompt.receipt) ?? records.at(-1);
  const within = records.filter((record) => record.receipt > prompt.receipt && record.receipt < next.receipt);
  const client = prompt.client;
  const event = (name, child = false) => hooks(client, name, child).filter((record) => within.includes(record));
  return {
    event,
    state: (name) => {
      const [view] = within.filter((record) => record.kind === "observation" && record.label === `${client}-${name}`);
      assert.equal(view?.runs.length, 1, `one Agent Session observed at ${client}-${name}`);
      assert.equal(view.runs[0].orphaned, false);
      return view.runs[0].state;
    },
    shell: (name, phase) => within.find((record) => record.kind === "command" && record.label === `${client}-${name}` && record.phase === phase),
  };
});
const only = (label) => { const runs = runsOf(label); assert.equal(runs.length, 1, label); return runs[0]; };
const overlap = (a, b) => a.startedAt < b.publishedAt && b.startedAt < a.publishedAt;
const promptOf = (record) => record.payload.prompt_id;

check("The hooks were subscribed exactly as `dashpot integrate claude-code` subscribes them, Dashpot's real publisher accepted every one, and nothing of the fixture was left running", () => {
  assert.equal(environment.version, "2.1.358 (Claude Code)");
  assert.deepEqual(environment.subscriptions, {
    events: ["SessionStart", "UserPromptSubmit", "Stop", "Interrupt", "StopFailure", "SubagentStart", "SubagentStop", "SessionEnd"],
    matched: [["PostToolUse", "EnterWorktree"], ["PostToolUse", "ExitWorktree"]],
  });
  assert.equal(environment.flags.DISABLE_AUTOUPDATER, "1");
  assert(of("hook").length > 0 && of("hook").every((record) => record.publisher.status === 0));
  assert.deepEqual(of("server.error"), []);
  assert(of("model.request").every((record) => record.available !== false), "every scripted tool was offered");
  assert.deepEqual(Object.keys(session), ["h", "f", "t", "c", "w"]);
  one("complete");
  assert.deepEqual(one("cleanup.remaining").pids, []);
});

check("An interrupted turn publishes one `Interrupt` and no `Stop`, from an SDK client's request, Esc in a terminal and Esc in a terminal attached to a `--bg` worker, and the session goes from running to waiting", () => {
  for (const [client, via] of [["h", "client"], ["t", "terminal"], ["w", "terminal"]]) {
    const turn = only(`${client}-hold`);
    const [prompt] = turn.event("UserPromptSubmit");
    const [interrupt, ...rest] = turn.event("Interrupt");
    assert.deepEqual(rest, []);
    assert.deepEqual(turn.event("Stop"), []);
    assert.deepEqual([interrupt.payload.source, interrupt.payload.reason, interrupt.payload.via], ["user", "stop", via]);
    assert.equal(promptOf(interrupt), promptOf(prompt));
    assert.deepEqual([turn.state("hold-working"), turn.state("hold-interrupted")], ["running", "waiting"]);
  }
});

check("A turn ended by an API error publishes one `StopFailure` and no `Stop` on each client, and the session reads waiting", () => {
  for (const client of ["h", "t", "w"]) {
    const turn = only(`${client}-fail`);
    const [prompt] = turn.event("UserPromptSubmit");
    const [failure, ...rest] = turn.event("StopFailure");
    assert.deepEqual(rest, []);
    assert.deepEqual([...turn.event("Stop"), ...turn.event("Interrupt")], []);
    assert.equal(typeof failure.payload.error, "string");
    assert.equal(promptOf(failure), promptOf(prompt));
    assert.equal(turn.state("fail-failed"), "waiting");
  }
});

check("Claude Code does not wait for a cut-short turn's hook: an SDK client's next prompt ran its `UserPromptSubmit` hook beside it in all six cases, the cut-short turn's finished last in at least one, each names its own prompt, and the next turn reads running until its `Stop`", () => {
  const late = [];
  for (const [label, event, next] of [["h-race", "Interrupt", "next"], ["h-queued-fail", "StopFailure", "dequeued"]]) {
    const turns = runsOf(label);
    assert.equal(turns.length, label === "h-race" ? 5 : 1);
    for (const turn of turns) {
      const [first, second] = turn.event("UserPromptSubmit");
      const [end] = turn.event(event);
      assert.equal(promptOf(end), promptOf(first));
      assert.notEqual(promptOf(second), promptOf(first));
      assert(overlap(end, second), `${label}: the two hooks ran at once`);
      late.push(end.publishedAt >= second.publishedAt);
      assert.equal(turn.state(`${next}-working`), "running");
      assert.equal(turn.state(`${next}-stopped`), "waiting");
      assert.equal(promptOf(turn.event("Stop")[0]), promptOf(second));
    }
  }
  assert(late.includes(true), "the cut-short turn's hook finished last at least once");
});

check("A person's next prompt in a terminal, typed after Esc, starts a turn that reads running", () => {
  const turn = only("t-race");
  const [first, second] = turn.event("UserPromptSubmit");
  assert.equal(promptOf(turn.event("Interrupt")[0]), promptOf(first));
  assert.notEqual(promptOf(second), promptOf(first));
  assert.deepEqual([turn.state("next-working"), turn.state("next-stopped")], ["running", "waiting"]);
});

check("An interrupt that comes once Dashpot's hook for the prompt has started but not finished leaves the session waiting: that hook does not complete, and no `Interrupt` does", () => {
  for (const client of ["h", "t"]) {
    const turn = only(`${client}-early`);
    const early = one("early", (record) => record.client === client);
    assert.deepEqual(early.started.map((record) => [record.event, record.session]), [["UserPromptSubmit", session[client]]]);
    assert.deepEqual(early.hooks, []);
    assert.equal(turn.state("early-interrupted"), "waiting");
  }
});

check("An interrupt that comes once Dashpot's hook for the prompt has finished, while another hook of the same prompt still runs, publishes nothing: no request is made, and the session reads running until its next turn ends", () => {
  for (const client of ["h", "t"]) {
    const turn = only(`${client}-slow`);
    const slow = one("slow", (record) => record.client === client);
    assert.deepEqual([slow.requested, slow.hooks], [false, ["UserPromptSubmit"]]);
    assert(turn.event("UserPromptSubmit")[0].receipt < one("interrupt", (record) => record.label === `${client}-slow`).receipt);
    assert.equal(turn.state("slow-interrupted"), "running");
  }
});

check("A prompt sent while a tool runs is taken in by the same turn, whose `prompt_id` does not change, and an interrupt then leaves the session waiting", () => {
  for (const client of ["h", "t"]) {
    const turn = only(`${client}-taken`);
    const prompts = turn.event("UserPromptSubmit");
    assert.equal(prompts.length, 2);
    const [interrupt] = turn.event("Interrupt");
    assert.deepEqual(prompts.map(promptOf), [promptOf(interrupt), promptOf(interrupt)]);
    assert(turn.shell("taken-in", "start").receipt < interrupt.receipt);
    assert.deepEqual([turn.state("taken-working"), turn.state("taken-interrupted")], ["running", "waiting"]);
  }
});

check("A prompt sent during a turn's last answer runs once that turn's `Stop` hook has finished. From an SDK client it publishes its `UserPromptSubmit` then and reads running; from a terminal it published it while queued, so its turn reads waiting", () => {
  for (const [client, view] of [["h", "running"], ["t", "waiting"]]) {
    const turn = only(`${client}-queued-stop`);
    const [first, second] = turn.event("UserPromptSubmit");
    const [stop, last] = turn.event("Stop");
    assert.equal(promptOf(stop), promptOf(first));
    assert.notEqual(promptOf(last), promptOf(first));
    if (client === "h") { assert(stop.publishedAt <= second.startedAt); assert.equal(promptOf(second), promptOf(last)); }
    else { assert(second.publishedAt < stop.startedAt); assert.equal(promptOf(second), promptOf(first)); }
    assert(stop.publishedAt <= turn.shell("after", "start").receiptTime);
    assert.deepEqual([turn.state("after-working"), turn.state("after-stopped")], [view, "waiting"]);
  }
});

check("A sub-agent that an API error ends publishes a `StopFailure` naming it and no `SubagentStop`, and holds its session running no longer", () => {
  for (const client of ["f", "t"]) {
    const turn = only(`${client}-delegate`);
    const [started] = turn.event("SubagentStart", true);
    const [failure, ...rest] = turn.event("StopFailure", true);
    assert.deepEqual(rest, []);
    assert.equal(failure.payload.agent_id, started.payload.agent_id);
    assert.deepEqual([...turn.event("SubagentStop", true), ...turn.event("StopFailure")], []);
    assert.equal(turn.state("delegate-later"), "waiting");
  }
});

check("`/clear` straight after Esc starts its `SessionEnd` hook before the `Interrupt` hook has finished. In all three cases the `Interrupt` finished first, and only the new conversation was then listed, waiting", () => {
  const clears = of("cleared");
  assert.equal(clears.length, 3);
  for (const [index, { ended, began, receipt }] of clears.entries()) {
    const own = (id, event) => one("hook", (record) => record.payload.session_id === id && record.event === event);
    const [interrupt, end] = [own(ended, "Interrupt"), own(ended, "SessionEnd")];
    assert.equal(end.payload.reason, "clear");
    assert(overlap(interrupt, end) && interrupt.publishedAt <= end.publishedAt, `clear ${index + 1}`);
    const [gone, now] = records.filter((record) => record.kind === "observation" && record.receipt > receipt);
    assert.deepEqual([gone.session, gone.runs], [ended, []]);
    assert.deepEqual([now.session, now.runs.map((run) => run.state)], [began, ["waiting"]]);
  }
});

check("A background sub-agent still working when its session's turn fails holds the session running, and the session reads waiting once it has stopped and the turn it wakes has ended", () => {
  for (const client of ["h", "t"]) {
    const turn = only(`${client}-bg-fail`);
    const [failure] = turn.event("StopFailure");
    const [stopped] = turn.event("SubagentStop", true);
    assert(failure.receipt < stopped.receipt);
    assert.equal(turn.state("bg-fail-failed"), "running");
    assert(turn.event("Stop")[0].receipt > stopped.receipt);
    assert.equal(turn.state("bg-fail-done"), "waiting");
  }
});

check("Esc in a terminal leaves a background sub-agent working, which holds the session running until its `SubagentStop`", () => {
  const turn = only("t-bg-hold");
  const [interrupt] = turn.event("Interrupt");
  const [stopped] = turn.event("SubagentStop", true);
  assert(interrupt.receipt < stopped.receipt && turn.shell("child-a", "end").receipt < stopped.receipt);
  assert.deepEqual([turn.state("bg-hold-working"), turn.state("bg-hold-interrupted"), turn.state("bg-hold-later")], ["running", "running", "waiting"]);
});

check("An SDK interrupt still kills a background sub-agent with no `SubagentStop`, so the session reads running until it ends (#419)", () => {
  const turn = only("h-bg-hold");
  assert.equal(turn.event("Interrupt").length, 1);
  assert(turn.shell("child-a", "start"));
  assert.equal(turn.shell("child-a", "end"), undefined);
  assert.deepEqual(turn.event("SubagentStop", true), []);
  assert.deepEqual([turn.state("bg-hold-interrupted"), turn.state("bg-hold-later")], ["running", "running"]);
  assert.equal(hooks("h", "SessionEnd").length, 1);
});

check("A prompt queued in a terminal behind a working turn publishes its `UserPromptSubmit` while queued, under the working turn's prompt; when Esc or an API error ends that turn the queued prompt runs at once with no hook of its own, so its turn reads waiting until its `Stop`", () => {
  for (const [label, event, next, view] of [["t-queued-hold", "Interrupt", "popped", "queued-hold-interrupted"], ["t-queued-fail", "StopFailure", "dequeued", "dequeued-working"]]) {
    const turn = only(label);
    const prompts = turn.event("UserPromptSubmit");
    assert.equal(prompts.length, 2);
    assert.equal(promptOf(prompts[0]), promptOf(prompts[1]));
    assert.equal(promptOf(turn.event(event)[0]), promptOf(prompts[0]));
    const [stop] = turn.event("Stop");
    assert.notEqual(promptOf(stop), promptOf(prompts[0]));
    const seen = records.find((record) => record.kind === "observation" && record.label === `t-${view}`);
    assert(turn.shell(next, "start").receipt < seen.receipt && seen.receipt < turn.shell(next, "end").receipt);
    assert.equal(turn.state(view), "waiting");
  }
});

check("2.1.317, which knows `StopFailure` but not `Interrupt`, opens a Settings Warning at each interactive start and publishes nothing until it is answered; headless it warns on stderr and runs. Either way it skips that subscription alone", () => {
  assert.equal(environment.older.version, "2.1.317 (Claude Code)");
  const starts = of("older.start");
  assert.deepEqual(starts.map((record) => record.start), [1, 2]);
  for (const record of starts) {
    assert.match(record.screen, /Settings Warning.*hooks\.Interrupt: Unknown hook event "Interrupt" was ignored.*the rest of the file is in effect/);
    assert.doesNotMatch(record.screen, /Unknown hook event "StopFailure"/);
    assert.deepEqual([record.beforeAnswer, record.afterAnswer], [[], ["SessionStart"]]);
  }
  const headless = one("older.headless");
  assert.equal(headless.status, 0);
  assert.match(headless.stderr, /hooks\.Interrupt\): Unknown hook event "Interrupt" was ignored/);
  assert.deepEqual(headless.hooks, ["SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"]);
});

for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`Verified ${checks.length} claims against ${records.length} records.`);
