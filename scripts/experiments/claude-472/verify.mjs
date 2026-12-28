// Independent verifier for the Issue #472 Claude Code trace: checks what a
// sub-agent's stop publishes while its own background work still runs, beside
// a final stop; when it resumes; what names the owner of a background task;
// and what Dashpot lists and Cleanup blocks on meanwhile, against the recorded
// hook, command and `dashpot worktree check --json` evidence.
//
// Usage: node verify.mjs <trace.jsonl> [--strict]
//
// The runner, its helpers and the Dashpot sources the trace hashes may change
// after the run. A difference from this checkout is reported, and fails only
// under --strict.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const strict = process.argv.includes("--strict");
const [file] = process.argv.slice(2).filter((argument) => !argument.startsWith("--"));
assert(file, "Pass the trace to verify");
const records = readFileSync(file, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const checks = [];
const check = (claim, test) => {
  try { test(); } catch (error) { console.error(`not ok - ${claim}`); throw error; }
  checks.push(claim);
};
const pinned = "2.1.358";
const names = ["final", "shell", "nested", "siblings", "task-stop", "killed", "timeout", "monitor", "handback", "handback-early"];
const scenario = (name) => {
  const start = records.findIndex((record) => record.kind === "scenario" && record.name === name);
  const end = records.findIndex((record) => record.kind === "scenario.end" && record.name === name);
  assert(start >= 0 && end > start, `scenario ${name}`);
  assert.equal(records[end].ok, true, `scenario ${name}: ${records[end].error}`);
  const scope = records.slice(start, end + 1);
  const hooks = scope.filter((record) => record.kind === "hook");
  return {
    scope, hooks,
    agent: (label) => scope.find((record) => record.kind === "agent" && record.label === `${name}-${label}`).agent,
    // The events Dashpot subscribes, in the order they were recorded.
    of: (event, agent) => hooks.filter((record) => !record.observeOnly && record.event === event && record.payload.agent_id === agent),
    command: (label, phase) => scope.find((record) => record.kind === "command" && record.label === `${name}-${label}` && record.phase === phase),
    probe: (label) => scope.find((record) => record.kind === "probe" && record.label === label),
    // The tool call that started a background task, as the unfiltered
    // PostToolUse saw it.
    launch: (agent, tool) => hooks.find((record) => record.event === "PostToolUse" && record.launch === undefined && record.payload.agent_id === agent && record.payload.tool_name === tool),
  };
};
const tasks = (stop) => stop.backgroundTasks.filter((task) => task.status === "running").map((task) => `${task.type}:${task.id}`).sort();
const listed = (probe) => { assert.equal(probe.store.length, 1); return probe.store[0].liveSubagents; };
const blockers = (probe) => [probe.checks.a.blockers, probe.checks.b.blockers];

const environment = records[0];
check(`the trace is of Claude Code ${pinned}, with the updater off, every scenario run, every publish successful, and nothing of the fixture left running`, () => {
  assert.equal(environment.kind, "environment");
  assert.equal(environment.version, `${pinned} (Claude Code)`);
  assert.equal(environment.flags.DISABLE_AUTOUPDATER, "1");
  assert.deepEqual(records.filter((record) => record.kind === "scenario").map((record) => record.name), names);
  for (const name of names) scenario(name);
  for (const record of records) if (record.kind === "hook" && !record.observeOnly) assert.equal(record.publisher.status, 0, `publisher failed at #${record.receipt}`);
  assert.deepEqual(records.filter((record) => record.kind === "server.error"), []);
  assert.deepEqual(records.find((record) => record.kind === "cleanup.remaining").pids, []);
});
const drift = Object.entries(environment.sourceSHA256).filter(([name, hash]) => {
  try { return createHash("sha256").update(readFileSync(path.join(checkout, name))).digest("hex") !== hash; } catch { return true; }
}).map(([name]) => name);
if (drift.length) {
  console.log(`note - sources changed since the run: ${drift.join(", ")}`);
  assert(!strict, "sources changed under --strict");
}

check("a stop while the sub-agent's own background work runs has the same fields and the same `stop_hook_active` as a final stop, and no task it lists names an owner", () => {
  const [final] = scenario("final").of("SubagentStop", scenario("final").agent("worker"));
  for (const [name, label] of [["shell", "worker"], ["nested", "worker"], ["siblings", "waiter"], ["task-stop", "worker"], ["killed", "worker"], ["timeout", "worker"], ["monitor", "worker"]]) {
    const run = scenario(name);
    const [interim] = run.of("SubagentStop", run.agent(label));
    assert.deepEqual(interim.payloadKeys, final.payloadKeys, name);
    assert.deepEqual([interim.payload.stop_hook_active, final.payload.stop_hook_active], [false, false]);
    assert(tasks(interim).length > 1, `${name}: its own work beside itself`);
    for (const task of interim.backgroundTasks) assert.deepEqual(task.keys, ["id", "type", "status", "description", task.type === "subagent" ? "agent_type" : "command"], `${name}: ${task.type}`);
  }
});

check("a stop lists the running tasks of the whole session, the stopping sub-agent among them, so a final stop can list another sub-agent's command and the Lead's", () => {
  const run = scenario("siblings");
  const [waiter, finisher] = [run.agent("waiter"), run.agent("finisher")];
  const own = run.launch(waiter, "Bash").toolResponse.backgroundTaskId;
  const lead = run.launch(undefined, "Bash").toolResponse.backgroundTaskId;
  const [final] = run.of("SubagentStop", finisher);
  assert.equal(run.of("SubagentStop", finisher).length, 1, "the finisher stopped once, for good");
  assert.deepEqual(tasks(final), [`shell:${lead}`, `shell:${own}`, `subagent:${finisher}`].sort());
  const [interim] = run.of("SubagentStop", waiter);
  assert.deepEqual(tasks(interim), [`shell:${lead}`, `shell:${own}`, `subagent:${waiter}`].sort());
});

check("the sub-agent resumes with a new `SubagentStart` under the same `agent_id` after its work ends, whichever kind it is and however it ends, and stops again", () => {
  for (const [name, label] of [["shell", "worker"], ["nested", "worker"], ["siblings", "waiter"], ["killed", "worker"], ["timeout", "worker"], ["monitor", "worker"], ["handback", "worker"], ["handback-early", "worker"]]) {
    const run = scenario(name);
    const agent = run.agent(label);
    const [starts, stops] = [run.of("SubagentStart", agent), run.of("SubagentStop", agent)];
    assert.deepEqual([starts.length, stops.length], [2, 2], name);
    assert(starts[0].receipt < stops[0].receipt && stops[0].receipt < starts[1].receipt && starts[1].receipt < stops[1].receipt, name);
    assert.deepEqual(tasks(stops[1]).filter((task) => task.startsWith("subagent:")), [`subagent:${agent}`]);
  }
});

check("no hook reports the end of a background command: between it and the resumption the only events, if any, are of a turn the Lead had begun before it", () => {
  for (const name of ["shell", "handback", "handback-early"]) {
    const run = scenario(name);
    const ended = run.command("bg", "end");
    const resumed = run.of("SubagentStart", run.agent("worker"))[1];
    assert(ended.receipt < resumed.receipt);
    // The Lead can still be answering the notice of the wait: its events carry
    // no agent and the `prompt_id` of a prompt submitted before the end.
    const begun = new Set(run.of("UserPromptSubmit").filter((record) => record.receipt < ended.receipt).map((record) => record.payload.prompt_id));
    const others = run.hooks.filter((record) => record.receipt > ended.receipt && record.receipt < resumed.receipt
      && (record.payload.agent_id || !["MessageDisplay", "Stop"].includes(record.event) || !begun.has(record.payload.prompt_id)));
    assert.deepEqual(others.map((record) => record.event), [], name);
  }
});

check("a nested sub-agent's end is its own `SubagentStop`", () => {
  const run = scenario("nested");
  const [stop] = run.of("SubagentStop", run.agent("reviewer"));
  assert(run.command("review", "end").receipt < stop.receipt);
  assert(stop.receipt < run.of("SubagentStart", run.agent("worker"))[1].receipt);
});

check("`TaskStop` on a waiting sub-agent ends its command and publishes neither boundary; the session's next `Stop` lists no task", () => {
  const run = scenario("task-stop");
  const agent = run.agent("worker");
  assert.equal(run.probe("task-stopped").commands["task-stop-bg"], false);
  assert.deepEqual([run.of("SubagentStart", agent).length, run.of("SubagentStop", agent).length], [1, 1]);
  assert.deepEqual(tasks(run.of("Stop").at(-1)), []);
});

check("a sub-agent that hands its report back while its command runs stops as one that waits, and resumes all the same", () => {
  const run = scenario("handback-early");
  const agent = run.agent("worker");
  const own = run.launch(agent, "Bash").toolResponse.backgroundTaskId;
  assert(run.scope.some((record) => record.event === "PreToolUse" && record.payload.agent_id === agent && record.payload.tool_name === "SubagentHandback"));
  assert.deepEqual(tasks(run.of("SubagentStop", agent)[0]), [`shell:${own}`, `subagent:${agent}`].sort());
});

check("the call that starts a task names both: its `PostToolUse` carries the sub-agent's `agent_id` and the task's id", () => {
  for (const [name, tool, key] of [["shell", "Bash", "backgroundTaskId"], ["timeout", "Bash", "backgroundTaskId"], ["nested", "Agent", "agentId"], ["monitor", "Monitor", "taskId"]]) {
    const run = scenario(name);
    const agent = run.agent("worker");
    const id = run.launch(agent, tool).toolResponse[key];
    assert(tasks(run.of("SubagentStop", agent)[0]).some((task) => task.endsWith(`:${id}`)), name);
  }
  // A command its timeout moved to the background never asked to run there.
  const moved = scenario("timeout");
  assert.equal(moved.launch(moved.agent("worker"), "Bash").background, undefined);
});

check("the notice the Lead gets of a waiting sub-agent has status `completed`, as a finished one's has", () => {
  for (const name of ["final", "shell", "monitor"]) {
    const run = scenario(name);
    const notices = run.scope.filter((record) => record.kind === "model.request" && record.label === `${name}-lead`).flatMap((record) => record.notice ?? []);
    assert.equal(notices.length, name === "final" ? 1 : 2, name);
    for (const notice of notices) assert.deepEqual([notice.task, notice.status], [run.agent("worker"), "completed"], name);
  }
});

check("the permission rule `Bash(run_in_background:true)` selects no call as a `PostToolUse` hook's `if`, while `Bash(*)` selects every Bash call, and the matchers `Agent` and `Monitor` select exactly their tools' calls", () => {
  assert(environment.launches.some(([, condition]) => condition === "Bash(run_in_background:true)"));
  const calls = records.filter((record) => record.kind === "hook" && record.event === "PostToolUse");
  const seen = (launch, tool) => calls.filter((record) => record.launch === launch && (!tool || record.payload.tool_name === tool)).map((record) => record.payload.tool_use_id).sort();
  assert(calls.some((record) => record.launch === undefined && record.background === true), "a background call was made");
  assert.deepEqual(seen("Bash(run_in_background:true)"), []);
  for (const [launch, tool] of [["Bash(*)", "Bash"], ["Agent", "Agent"], ["Monitor", "Monitor"]]) {
    assert(seen(launch).length, launch);
    assert.deepEqual(seen(launch), seen(undefined, tool), launch);
  }
});

check("a sub-agent that waits on a command is not listed and holds no `sub-agent` blocker, though its command runs; only a command running inside a Worktree blocks that Worktree, as a process", () => {
  const inside = scenario("shell").probe("waiting");
  assert.equal(inside.commands["shell-bg"], true);
  assert.deepEqual([listed(inside), blockers(inside)], [[], [["process"], []]]);
  for (const [name, label] of [["timeout", "waiting"], ["monitor", "waiting"], ["handback", "waiting"], ["handback-early", "handed-back"]]) {
    const outside = scenario(name).probe(label);
    assert.equal(outside.commands[`${name}-bg`], true, name);
    assert.deepEqual([listed(outside), blockers(outside)], [[], [[], []]], name);
  }
});

check("a sub-agent that waits on one of its own is not listed either, but the one it waits on is, and holds the blocker", () => {
  const run = scenario("nested");
  const waiting = run.probe("waiting");
  assert.deepEqual([listed(waiting), blockers(waiting)], [[run.agent("reviewer")], [["sub-agent"], ["sub-agent"]]]);
});

check("the resumed sub-agent is listed and blocks every Worktree again until its final stop", () => {
  for (const name of ["shell", "nested"]) {
    const run = scenario(name);
    const [resumed, stopped] = [run.probe("resumed"), run.probe("stopped")];
    assert.deepEqual([listed(resumed), blockers(resumed)], [[run.agent("worker")], [["sub-agent"], ["sub-agent"]]], name);
    assert.deepEqual([listed(stopped), blockers(stopped)], [[], [[], []]], name);
  }
});

for (const claim of checks) console.log(`ok - ${claim}`);
