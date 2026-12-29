// Independent verifier for the Issue #517 Claude Code trace: checks what each
// `Stop` listed in `background_tasks`, which session each command's end woke,
// and what Dashpot kept and showed beside each step, without importing the
// runner or Dashpot.
//
//   node verify.mjs <trace.jsonl> [--strict]
//
// The runner and its helpers must be the ones the trace recorded. A Dashpot
// source may change after the run: that is reported, and fails only under
// --strict.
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
const checks = [];
const check = (claim, test) => { try { test(); } catch (error) { error.message = `${claim}: ${error.message}`; throw error; } checks.push(claim); };

const [environment] = records;
assert.equal(environment.kind, "environment");
const drifted = (hashes) => Object.entries(hashes)
  .filter(([file, digest]) => !existsSync(path.join(checkout, file)) || createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex") !== digest)
  .map(([file]) => file);
assert.deepEqual(drifted(environment.experimentSHA256), [], "the runner and helpers are the ones the run recorded");
const changed = drifted(environment.sourceSHA256);
assert(!(strict && changed.length), `Dashpot sources changed since this trace was recorded: ${changed.join(", ")}`);
if (changed.length) console.log(`note - Dashpot sources changed since this trace was recorded: ${changed.join(", ")}`);

// One scenario's records, its hooks, and the session its client started.
const scenario = (name) => {
  const start = records.findIndex((record) => record.kind === "scenario" && record.name === name);
  const end = records.findIndex((record) => record.kind === "scenario.end" && record.name === name);
  assert(start >= 0 && end > start, `scenario ${name} ran`);
  assert.equal(records[end].ok, true, `scenario ${name}: ${records[end].error}`);
  const within = records.slice(start, end);
  const hooks = within.filter((record) => record.kind === "hook");
  const first = within.find((record) => record.kind === "client").session;
  const wait = (label) => within.find((record) => record.kind === "wait" && record.label === label);
  // What Dashpot kept and showed of `session` at one step.
  const at = (label, session = first) => {
    const probe = within.find((record) => record.kind === "probe" && record.label === label);
    const only = (rows) => { const own = rows.filter((row) => row.session === session); assert.equal(own.length, 1, `${label}: one row`); return own[0]; };
    return { receipt: probe.receipt, commands: Object.values(probe.commands), kept: only(probe.kept), shown: only(probe.shown) };
  };
  // The first such hook after a record, or the last before it.
  const after = (receipt, event, test = () => true) => hooks.find((hook) => hook.receipt > receipt && hook.event === event && test(hook));
  const before = (receipt, event) => hooks.findLast((hook) => hook.receipt < receipt && hook.event === event);
  return { within, hooks, first, wait, at, after, before };
};
const listed = (stop) => stop.backgroundTasks.map(({ type, status }) => `${type} ${status}`);
const shells = (count) => Array(count).fill("shell running");
// The session waits, and Dashpot keeps and shows this many commands.
const waiting = (seen, count) => {
  assert.equal(seen.kept.state, "waiting");
  assert.equal(seen.kept.backgroundCommands, count || null);
  assert.equal(seen.shown.state, "waiting");
  assert.equal(seen.shown.backgroundCommands, count || null);
};
const notice = (hook) => hook.prompt?.taskNotification === true;

const names = ["clear", "fork", "compact", "interrupt", "killed", "stopped", "stopped-compact"];
check("the run was of Claude Code 2.1.358 and completed every scenario", () => {
  assert.equal(environment.version, "2.1.358 (Claude Code)");
  assert.deepEqual(environment.scenarios, names);
  names.forEach(scenario);
});
check("every hook was published without an error, and no fixture process outlived the run", () => {
  for (const hook of records.filter((record) => record.kind === "hook")) assert.deepEqual(hook.publisher, { status: 0 });
  assert.equal(records.at(-1).kind, "cleanup");
  assert.equal(records.at(-1).remaining, 0);
});
check("a turn's Stop lists each command it left running as a shell with its command line, and Dashpot counts them", () => {
  for (const name of names) {
    const run = scenario(name);
    const count = name === "clear" || name === "fork" ? 2 : 1;
    const seen = run.at("waiting");
    const stop = run.before(seen.receipt, "Stop");
    assert.deepEqual(listed(stop), shells(count));
    for (const task of stop.backgroundTasks) assert.deepEqual(task.keys, ["id", "type", "status", "description", "command"]);
    assert.deepEqual(seen.commands, Array(count).fill(true));
    waiting(seen, count);
  }
});
check("a kept record holds no command line, and its backgroundCommands is only ever a number", () => {
  for (const probe of records.filter((record) => record.kind === "probe")) for (const { backgroundCommands, holdsCommandLine } of probe.kept) {
    assert(backgroundCommands === null || Number.isInteger(backgroundCommands));
    assert.equal(holdsCommandLine, false);
  }
});
check("no SessionStart, SessionEnd, UserPromptSubmit or Interrupt lists background tasks", () => {
  const seen = new Set();
  for (const hook of records.filter((record) => record.kind === "hook" && !/Stop$/.test(record.event))) { seen.add(hook.event); assert(!hook.payloadKeys.includes("background_tasks"), hook.event); }
  for (const event of ["SessionStart", "SessionEnd", "UserPromptSubmit", "Interrupt"]) assert(seen.has(event), event);
});
// The session that went on in the first one's place, woken by each command's
// end, whose own Stops list what still runs.
const goesOn = (run, next) => {
  for (const [label, left] of [["one ended", 1], ["both ended", 0]]) {
    assert.equal(run.wait(`${label} notification`).met, true);
    const seen = run.at(label, next);
    const woken = run.before(seen.receipt, "UserPromptSubmit");
    const stop = run.before(seen.receipt, "Stop");
    assert(notice(woken) && woken.receipt < stop.receipt);
    assert.equal(woken.payload.session_id, next);
    assert.equal(stop.payload.session_id, next);
    assert.deepEqual(listed(stop), shells(left));
    waiting(seen, left);
  }
};
check("/clear: the commands run on; the next session shows none until its first Stop, which lists both, and their ends wake it", () => {
  const run = scenario("clear");
  const start = run.after(0, "SessionStart", (hook) => hook.payload.source === "clear");
  const ended = run.after(0, "SessionEnd");
  const next = start.payload.session_id;
  assert.notEqual(next, run.first);
  assert.deepEqual([ended.payload.session_id, ended.payload.reason], [run.first, "clear"]);
  assert(ended.receipt < start.receipt);
  assert.equal(ended.hostPid, start.hostPid);
  const cleared = run.at("cleared", next);
  assert.deepEqual(cleared.commands, [true, true]);
  waiting(cleared, 0);
  const prompted = run.at("prompted", next);
  const stop = run.before(prompted.receipt, "Stop");
  assert.equal(stop.payload.session_id, next);
  assert.deepEqual(listed(stop), shells(2));
  waiting(prompted, 2);
  goesOn(run, next);
});
check("\"Move to background and exit\": the fork starts in another Host Process within a second of the first session's end, names no origin, shows none until its first Stop, and is woken", () => {
  const run = scenario("fork");
  const start = run.after(0, "SessionStart", (hook) => hook.payload.source === "fork");
  const ended = run.after(0, "SessionEnd");
  const next = start.payload.session_id;
  assert.notEqual(next, run.first);
  assert.equal(ended.payload.session_id, run.first);
  // Two processes publish these, so either can be first.
  assert(Math.abs(start.receiptTime - ended.receiptTime) < 1000);
  assert.notEqual(ended.hostPid, start.hostPid);
  assert(!start.payloadKeys.some((key) => /parent|origin|fork|from/.test(key)), start.payloadKeys.join());
  const forked = run.at("forked", next);
  assert.deepEqual(forked.commands, [true, true]);
  waiting(forked, 0);
  goesOn(run, next);
});
check("/compact: the same session waits on the same command, and its end wakes it", () => {
  const run = scenario("compact");
  const start = run.after(0, "SessionStart", (hook) => hook.payload.source === "compact");
  assert.equal(start.payload.session_id, run.first);
  const seen = run.at("compacted");
  assert.deepEqual([seen.commands, seen.kept.event], [[true], "SessionStart"]);
  waiting(seen, 1);
  assert.equal(run.wait("ended notification").met, true);
  waiting(run.at("ended"), 0);
});
check("an interrupted turn drops the count, though the earlier command runs on and its end wakes the session", () => {
  const run = scenario("interrupt");
  const seen = run.at("interrupted");
  assert.deepEqual([seen.commands, seen.kept.event], [[true, false], "Interrupt"]);
  waiting(seen, 0);
  assert.equal(run.wait("ended notification").met, true);
});
check("a command killed from outside wakes the session, whose Stop lists none", () => {
  const run = scenario("killed");
  assert.equal(run.wait("killed notification").met, true);
  const seen = run.at("killed");
  assert.deepEqual(listed(run.before(seen.receipt, "Stop")), []);
  waiting(seen, 0);
});
const unannounced = (run, name) => {
  assert.equal(run.wait(`${name} command gone`).met, true);
  for (const label of ["stopped notification", "stopped Stop"]) assert.deepEqual([run.wait(label).met, run.wait(label).timeout], [false, 20000]);
  const seen = run.at("stopped");
  assert.deepEqual(seen.commands, [false]);
  waiting(seen, 1);
  return seen;
};
check("a command the person stops in /tasks publishes nothing for 40 s, so the count stays until the next Stop", () => {
  const run = scenario("stopped");
  unannounced(run, "stopped");
  const prompted = run.at("prompted");
  assert.deepEqual(listed(run.before(prompted.receipt, "Stop")), []);
  waiting(prompted, 0);
});
check("a /compact after that lists no task in its helper's SubagentStop, which ends the count", () => {
  const run = scenario("stopped-compact");
  const stopped = unannounced(run, "stopped-compact");
  const helper = run.after(stopped.receipt, "SubagentStop");
  const start = run.after(stopped.receipt, "SessionStart", (hook) => hook.payload.source === "compact");
  assert(helper.receipt < start.receipt);
  assert.deepEqual(listed(helper), []);
  waiting(run.at("compacted"), 0);
});
for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`${checks.length} checks passed`);
