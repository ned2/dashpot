// Independent verifier for a Claude Code 518 headless-exit trace. Checks each
// client's exit, the marks and records its hooks left, and what Dashpot said
// afterwards against the claims the documentation makes, without importing the
// runner or Dashpot.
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

// Every client and observation of one scenario, in order: a scenario's name is
// `<what it does>/<output mode>`, and it repeats.
const both = ["text", "stream-json"];
const all = ["text", "json", "stream-json", "stream-input"];
const runs = (name, repeats) => {
  const starts = of("scenario", (record) => record.scenario === name);
  assert.deepEqual(starts.map((record) => record.repeat), Array.from({ length: repeats }, (_, index) => index + 1), name);
  return starts.map((start) => {
    const end = of("scenario.end", (record) => record.scenario === name && record.repeat === start.repeat);
    assert.equal(end.length, 1, `${name} ${start.repeat} ended`);
    const within = records.filter((record) => record.receipt > start.receipt && record.receipt < end[0].receipt);
    const kind = (wanted) => within.filter((record) => record.kind === wanted);
    return { name, clients: kind("client"), views: kind("observation"), stops: kind("stop"), commands: kind("command") };
  });
};
const invoked = (client, event) => client.marks.filter((mark) => mark.event === event);
const finished = (client, event) => client.hooks.filter((hook) => hook.event === event);
// The client invoked one `SessionEnd`, waited for its publisher, then exited.
const published = (client) => {
  assert.equal(invoked(client, "SessionEnd").length, 1);
  const [end, ...more] = finished(client, "SessionEnd");
  assert.deepEqual(more, []);
  assert.equal(end.payload.reason, "other");
  assert.equal(end.publisher.status, 0);
  assert.equal(end.host, client.pid);
  assert(end.publishedAt <= client.exit.at, "the hook finished before the client exited");
  assert.deepEqual(client.left, [], "no process outlived it");
};
// The command it ran outlived it, and blocked the Worktree through a `process`
// obstacle, until the runner ended it.
const outlived = (client) => {
  assert(client.left.length > 0);
  const blocking = client.leftObstacles.filter((obstacle) => obstacle.kind === "process");
  assert.equal(blocking.length, 1);
  for (const { pid } of client.left) assert(blocking[0].detail.includes(`pid ${pid} (`), blocking[0].detail);
};
const unpublished = (client) => {
  assert.deepEqual([client.exit.status, client.exit.signal], [null, "SIGKILL"]);
  assert.deepEqual([invoked(client, "SessionEnd"), finished(client, "SessionEnd")], [[], []]);
  outlived(client);
};
const sessionOf = (client) => client.hooks[0].payload.session_id;
const kinds = (view) => view.obstacles.map((obstacle) => obstacle.kind);
// Nothing left of the session: no live record, no run, nothing in the way.
const clear = (view) => {
  assert.deepEqual(view.before.sessions.filter((session) => session.state !== "ended"), []);
  assert.deepEqual([view.before.work, view.runs, view.removable, view.obstacles], [[], [], true, []]);
  assert.match(view.show.stdout, /^no active Issue work at this worktree\n/);
};
// One Orphaned Agent Run of the client's session, which alone blocks.
const orphan = (view, client) => {
  const [run, ...more] = view.before.work;
  assert.deepEqual(more, []);
  assert.deepEqual([run.sessionId, run.issueReference, run.pid], [sessionOf(client), "issue-1", client.pid]);
  assert.equal(view.removable, false);
  assert.deepEqual(kinds(view), ["agent-run"]);
  assert.equal(view.obstacles[0].detail, `Orphaned Agent Run on issue-1 for claude-code pid ${client.pid}`);
  assert.deepEqual(view.runs, [{ session: `claude-code pid ${client.pid}`, state: "unknown", orphaned: true, startedAt: run.startedAt }]);
  assert.match(view.show.stdout, new RegExp(`^claude-code pid ${client.pid}: issue-1 `));
  // The hook record stays while the run needs it.
  assert.deepEqual(view.after.sessions.map((session) => session.sessionId), [run.sessionId]);
  assert.deepEqual(view.after.work, view.before.work);
  return run;
};

check("Claude Code 2.1.358, its updater off, ran every scenario to its end with the hooks `dashpot integrate claude-code` subscribes; every hook that finished was invoked and its publisher succeeded; nothing of the fixture was left running", () => {
  assert.equal(environment.version, "2.1.358 (Claude Code)");
  assert.equal(environment.subscriptions.timeout, 10);
  assert.equal(environment.flags.DISABLE_AUTOUPDATER, "1");
  assert.deepEqual([of("scenario.failed"), of("server.error")], [[], []]);
  assert.equal(of("complete").length, 1);
  assert.deepEqual(of("cleanup.remaining").map((record) => record.pids), [[]]);
  assert(of("model.request").every((record) => record.offered !== false), "every scripted tool was offered");
  for (const client of of("client")) for (const hook of client.hooks) {
    assert(client.marks.some((mark) => mark.pid === hook.mark && mark.event === hook.event), "a mark for every finished hook");
    assert.equal(hook.publisher.status, 0);
  }
});

const repeats = (mode) => both.includes(mode) ? 10 : 3;
check("In every output mode a client with nothing left running exits 0 after one `SessionEnd`, reason `other`, whose hook it waits for, and Dashpot lists nothing of it", () => {
  for (const mode of all) for (const { clients: [client], views: [view] } of runs(`idle/${mode}`, repeats(mode))) {
    assert.equal(client.exit.status, 0);
    published(client);
    clear(view);
  }
});

check("In every output mode a client whose turn left a background command running waits for the command to end, takes one more turn, then exits 0 with the same `SessionEnd`", () => {
  for (const mode of all) for (const { clients: [client], views: [view], commands } of runs(`background/${mode}`, repeats(mode))) {
    const [first, second, ...more] = finished(client, "Stop");
    assert.deepEqual([more, first.running, second.running], [[], ["shell"], []]);
    assert.deepEqual(commands.map((record) => record.phase), ["start", "end"]);
    assert(commands[1].receiptTime - first.publishedAt > 5000, "longer than 2.1.289's 5 s");
    assert(commands[1].receiptTime < second.startedAt);
    assert.equal(client.exit.status, 0);
    published(client);
    clear(view);
  }
});

check("In every output mode a client whose turn an API error ended exits 1 with the same `SessionEnd`", () => {
  for (const mode of all) for (const { clients: [client], views: [view] } of runs(`fail/${mode}`, 3)) {
    assert.equal(client.exit.status, 1);
    assert.equal(invoked(client, "StopFailure").length, 1);
    published(client);
    clear(view);
  }
});

check("A client that stops waiting for a background sub-agent, at its wait ceiling, exits 0 with the same `SessionEnd`, and Dashpot lists nothing of it", () => {
  for (const mode of both) for (const { clients: [client], views: [view], commands } of runs(`capped/${mode}`, 3)) {
    assert.equal(client.ceiling, 2000);
    assert.deepEqual(commands.map((record) => record.phase), ["start"]);
    assert.deepEqual([client.exit.status, finished(client, "SubagentStart").length, finished(client, "SubagentStop").length], [0, 1, 0]);
    const waited = client.exit.at - finished(client, "Stop").at(-1).publishedAt;
    assert(waited >= 1900 && waited < 5000, `exited ${waited} ms after its turn`);
    assert.match(client.stderr, /Background tasks still running 2s after the last turn/);
    published(client);
    clear(view);
  }
});

check("A client waits for a `SessionEnd` hook that takes 3 s", () => {
  for (const mode of both) for (const { clients: [client] } of runs(`slow-end/${mode}`, 3)) {
    const [end] = finished(client, "SessionEnd");
    assert(end.publishedAt - end.startedAt >= 3000);
    published(client);
  }
});

check("A bound client that exits without `work stop`, or that SIGINT or SIGTERM ends in its turn, publishes `SessionEnd`, which ends its Agent Run", () => {
  for (const mode of both) for (const [name, sent, status] of [["bound-idle", undefined, 0], ["bound-SIGINT", "SIGINT", 0], ["bound-SIGTERM", "SIGTERM", 143]]) {
    for (const { clients: [client], views: [view] } of runs(`${name}/${mode}`, 3)) {
      assert.deepEqual([client.sent, client.exit.status], [sent, status], name);
      published(client);
      clear(view);
    }
  }
  // Each had bound its run: the `work start` it ran had succeeded.
  const bound = of("model.request", (record) => /^bound-/.test(record.label ?? "") && record.step === 1);
  assert.equal(bound.length, of("client", (client) => /^bound-/.test(client.work)).length);
  assert(bound.every((record) => /^started work on issue-1/.test(record.outcome.text)), bound[0]?.outcome.text);
});

check("An unbound client killed with SIGKILL publishes no `SessionEnd`. Its record stays, `running` or `waiting`, until observation finds its Host Process gone and removes it; meanwhile neither `work show`, Cleanup nor the listing counts it", () => {
  for (const mode of both) for (const [name, state, event] of [["killed-running", "running", "UserPromptSubmit"], ["killed-waiting", "waiting", "Stop"]]) {
    for (const { clients: [client], views: [view] } of runs(`${name}/${mode}`, 3)) {
      unpublished(client);
      const kept = [{ sessionId: sessionOf(client), state, event }];
      assert.deepEqual([view.before.sessions, view.checked.sessions, view.after.sessions], [kept, kept, []]);
      assert.deepEqual([view.removable, view.obstacles, view.runs], [true, [], []]);
      assert.match(view.show.stdout, /^no active Issue work at this worktree\n/);
    }
  }
});

check("The command a client killed with SIGKILL was running outlives it and blocks the Worktree's Cleanup with a `process` obstacle; no process outlives a client that published `SessionEnd`", () => {
  const killed = of("client", (client) => client.sent === "SIGKILL");
  assert.equal(killed.length, 42);
  killed.forEach(outlived);
  assert(of("client", (client) => client.sent !== "SIGKILL").every((client) => client.left.length === 0));
});

check("A bound client killed with SIGKILL leaves an Orphaned Agent Run, which, once the command it left running has ended, alone blocks its Worktree's Cleanup until the `work stop --session` the blocker gives", () => {
  for (const mode of both) for (const { clients: [client], views: [before, after], stops: [stop] } of runs(`killed-stop/${mode}`, 3)) {
    unpublished(client);
    orphan(before, client);
    assert.match(stop.given, /^cd \$ROOT\/sibling && dashpot work stop --session \S+$/);
    assert.equal(stop.given, before.obstacles[0].command);
    assert.deepEqual([stop.status, stop.stdout], [0, `stopped orphaned work on issue-1 for claude-code pid ${client.pid}\n`]);
    assert.deepEqual([after.before.work, after.runs, after.removable, after.obstacles], [[], [], true, []]);
  }
});

// What a resumed session's `SessionStart` hook told the agent.
const told = (client) => finished(client, "SessionStart")[0].publisher.stdout;
check("The session resumed with `claude -p --resume` in the same Worktree continues the run and is told so, and its exit then ends the run", () => {
  for (const mode of both) for (const { clients: [killed, resumed], views: [before, after] } of runs(`killed-resume/${mode}`, 3)) {
    unpublished(killed);
    const run = orphan(before, killed);
    assert.equal(sessionOf(resumed), run.sessionId);
    assert(told(resumed).includes(`started ${run.startedAt}`) && told(resumed).includes("its Agent Run continued"));
    published(resumed);
    clear(after);
  }
});

check("A resumed session killed again leaves the same run orphaned under its new Host Process; one that runs `work stop` itself ends the run, whatever kills it then", () => {
  const stopped = of("model.request", (record) => record.label === "stop-hold" && record.step === 1);
  assert.equal(stopped.length, 6);
  assert(stopped.every((record) => /^stopped work on issue-1/.test(record.outcome.text)));
  for (const mode of both) for (const { clients: [killed, resumed, stopping], views: [first, second, third] } of runs(`killed-again/${mode}`, 3)) {
    [killed, resumed, stopping].forEach(unpublished);
    const run = orphan(first, killed);
    const again = orphan(second, resumed);
    assert.deepEqual([again.sessionId, again.startedAt], [run.sessionId, run.startedAt]);
    assert.notEqual(resumed.pid, killed.pid);
    assert(told(stopping).includes("its Agent Run continued"));
    assert.deepEqual([third.before.work, third.runs, third.removable, third.obstacles], [[], [], true, []]);
  }
});

for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`Verified ${checks.length} claims against ${records.length} records.`);
