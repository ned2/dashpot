// Independent verifier for a Claude Code 531 permission-prompt trace. Checks
// when each session's transcript file was modified against the times its
// prompt opened and was answered, without importing the runner.
//
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const checkout = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const [tracePath] = process.argv.slice(2).filter((argument) => !argument.startsWith("--"));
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

// The trace names the exact sources that produced it, this file included. All
// are the experiment's own, so `--strict` has nothing further to add.
const environment = records[0];
assert.equal(environment.kind, "environment");
const changed = Object.entries(environment.sourceSHA256)
  .filter(([file, digest]) => !existsSync(path.join(checkout, file)) || createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex") !== digest)
  .map(([file]) => file);
assert.deepEqual(changed, [], "the runner, wrapper, helpers and verifier are the ones the run recorded");

const quiet = ["terminal-answered", "terminal-denied", "terminal-escaped", "bg-answered", "bg-denied", "auto-rule", "auto-unchecked", "bg-auto"];
const child = ["child-background", "child-later", "child-denied"];
const beside = ["beside-child-working", "bg-beside-child", "beside-child-ending", "beside-command", "parallel-child", "parallel-children"];
const names = [...quiet, ...child, ...beside, "parallel-command"];
// A write this soon after the ask is the message that made the tool call.
const SETTLED = 1000;
const run = (name) => {
  const start = one("scenario", (record) => record.scenario === name);
  const mine = (kind) => of(kind, (record) => record.scenario === name);
  const hooks = of("hook", (record) => record.payload.session_id === start.session);
  const [asked] = mine("asked");
  const ask = records.find((record) => record.receipt === asked.hook);
  const [answer] = mine("answer");
  const writes = of("transcript", (record) => record.session === start.session && record.agent === null);
  const childWrites = of("transcript", (record) => record.session === start.session && record.agent !== null);
  const opened = ask.startedAt;
  const closed = answer.receiptTime;
  return {
    start, hooks, ask, asked, answer, opened, closed, childWrites, listed: mine("listed")[0], after: mine("after")[0],
    early: writes.filter((record) => record.mtimeMs > opened && record.mtimeMs <= opened + SETTLED),
    open: writes.filter((record) => record.mtimeMs > opened + SETTLED && record.mtimeMs < closed),
    next: writes.find((record) => record.mtimeMs >= closed),
    during: (event) => hooks.filter((record) => record.event === event && record.startedAt > opened && record.startedAt < closed),
    notified: hooks.find((record) => record.payload.notification_type === "permission_prompt"),
  };
};
const typesOf = (writes) => [...new Set(writes.flatMap((record) => record.lines.map((line) => line.operation ? `${line.type}:${line.operation}` : line.type)))].sort();

check("Every scenario ran to its end on Claude Code 2.1.358, against the loopback model, and left no process running", () => {
  assert.equal(environment.version, "2.1.358 (Claude Code)");
  assert.equal(environment.flags.DISABLE_AUTOUPDATER, "1");
  assert.deepEqual(of("server.error"), []);
  assert.deepEqual(of("scenario.failed"), []);
  assert(of("model.request").every((record) => record.available), "every scripted tool was offered");
  assert.deepEqual(of("scenario.end").map((record) => record.scenario).sort(), [...names].sort());
  one("complete");
  assert.deepEqual(one("cleanup.remaining").pids, []);
});

check("Each prompt stayed open for at least 70 s: the file its command creates did not exist until it was answered, and `claude agents` listed the session as waiting on a permission prompt 20 s in and at the answer", () => {
  for (const name of names) {
    const { opened, closed, asked, listed, answer, after, start } = run(name);
    assert(closed - opened >= 70000, `${name}: ${closed - opened} ms`);
    assert.deepEqual([asked.marked, listed.marked, answer.marked, after.marked], [false, false, false, start.answer === "answered"], name);
    for (const entry of [listed.agent, answer.agent]) assert.deepEqual([entry.status, entry.waitingFor], ["waiting", "permission prompt"], name);
  }
});

check("With nothing else of the session at work, its transcript was not modified from 1 s after the ask until the answer, in a terminal, in a `--bg` session, attaching to it included, and in auto mode", () => {
  for (const name of quiet) assert.deepEqual(typesOf(run(name).open), [], name);
});

check("An answer, a refusal and Esc each modified the transcript within 1 s", () => {
  for (const name of quiet) { const { next, closed } = run(name); assert(next.mtimeMs - closed < 1000, `${name}: ${next.mtimeMs - closed} ms`); }
});

check("`PermissionRequest` can run before the message that made the call is written: the transcript was modified after some of those hooks started, and within 1 s", () => {
  const late = names.filter((name) => run(name).ask.event === "PermissionRequest" && run(name).early.length > 0);
  assert(late.length > 0);
  console.log(`note - written after the PermissionRequest hook started: ${late.map((name) => `${name} ${Math.round(Math.max(...run(name).early.map((record) => record.mtimeMs)) - run(name).opened)} ms`).join(", ")}`);
});

check("`Notification` of type `permission_prompt` followed `PermissionRequest` by 5 to 8 s", () => {
  for (const name of names) {
    const { ask, notified } = run(name);
    if (ask.event !== "PermissionRequest") continue;
    const after = notified.startedAt - ask.startedAt;
    assert(after >= 5000 && after < 8000, `${name}: ${after} ms`);
  }
});

check("An auto-mode prompt for a call the safety check could not judge published `Notification` and no `PermissionRequest`", () => {
  const { hooks, ask } = run("auto-unchecked");
  assert.equal(ask.event, "Notification");
  assert.deepEqual(hooks.filter((record) => record.event === "PermissionRequest"), []);
});

check("While the session's prompt was open and its background sub-agent worked, the session's own transcript was modified, more than 1 s after `Notification` too, in a terminal and in a `--bg` session", () => {
  for (const name of ["beside-child-working", "bg-beside-child"]) {
    const { open, notified, during } = run(name);
    assert.deepEqual(typesOf(open), ["file-history-snapshot"], name);
    assert(open.some((record) => record.mtimeMs > notified.startedAt + 1000), name);
    assert.deepEqual(during("SubagentStop"), [], name);
  }
});

check("A background sub-agent or a background command that ended while the prompt was open modified the transcript with a queued notice", () => {
  for (const name of ["beside-child-ending", "beside-command", "parallel-child"]) assert(typesOf(run(name).open).includes("queue-operation:enqueue"), name);
});

check("A sub-agent that ended while another prompt was open published `SubagentStop`, a subscribed lifecycle event, before the answer", () => {
  for (const name of ["beside-child-ending", "parallel-child", "parallel-children"]) assert.equal(run(name).during("SubagentStop").length, 1, name);
});

check("While one sub-agent's prompt was open, another's end began and ended a whole turn of the session, `UserPromptSubmit` and `Stop` included", () => {
  const { ask, during, open } = run("parallel-children");
  assert(ask.payload.agent_id);
  assert.deepEqual([during("UserPromptSubmit").length, during("Stop").length], [1, 1]);
  assert(typesOf(open).includes("user"));
});

check("A sub-agent's `PermissionRequest` names it in `agent_id` and the session's transcript in `transcript_path`; its `Notification` names no sub-agent", () => {
  for (const name of [...child, "parallel-children"]) {
    const { ask, notified, start } = run(name);
    assert(ask.payload.agent_id, name);
    assert(ask.payload.transcript_path.endsWith(`/${start.session}.jsonl`), name);
    assert(!notified.payloadKeys.includes("agent_id"), name);
  }
});

check("The answer to a sub-agent's prompt can leave the session's transcript alone: it was next modified more than 7 s later, once the sub-agent had ended, while the sub-agent's own file was modified within 1 s", () => {
  const { next, closed, childWrites, hooks } = run("child-later");
  assert(next.mtimeMs - closed > 7000, `${next.mtimeMs - closed} ms`);
  const [stop] = hooks.filter((record) => record.event === "SubagentStop");
  assert(stop.startedAt > closed && stop.startedAt < next.mtimeMs);
  assert(childWrites.some((record) => record.mtimeMs >= closed && record.mtimeMs - closed < 1000));
});

check("A call made in the same message as a command still running raises its prompt only when that command ends", () => {
  const { opened, open } = run("parallel-command");
  const end = one("command", (record) => record.label === "parallel-command" && record.phase === "end");
  assert(opened >= end.receiptTime - 200 && opened - end.receiptTime < 2000);
  assert.deepEqual(open, []);
});

for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`Verified ${checks.length} claims against ${records.length} records.`);
