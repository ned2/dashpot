// Independent verifier for a Claude Code 944 trace: checks which Bash calls ran
// each `if` pattern's hook, who was refused, what the model was shown and what
// became of the Issue work against what ADR 0253 and the harness reference say,
// without importing the runner or Dashpot.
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
const of = (kind, part, test = () => true) => records.filter((record) => record.kind === kind && record.part === part && test(record));
const check = (claim, test) => { test(); console.log(`ok - ${claim}`); };

const environment = records[0];
assert.equal(environment.version, `${expectedVersion} (Claude Code)`);
assert(environment.sourceSHA256, "the run covered every part");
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
assert(records.every((record) => record.kind !== "server.error"));

// Each Bash call of a part: the hooks that ran for it and what the model got.
const calls = (part, label) => of("call", part, (record) => record.tool === "Bash" && (!label || record.label === label)).map((call) => {
  const hooks = of("hook", part, (record) => record.payload.tool_use_id === call.toolUseId && record.payload.hook_event_name === "PreToolUse");
  return { ...call, probes: hooks.filter((record) => record.probe !== null).map((record) => record.probe), dashpot: hooks.filter((record) => record.probe === null),
    payload: hooks[0]?.payload, keys: hooks[0]?.payloadKeys, result: of("model.request", part, (record) => record.result?.toolUseId === call.toolUseId)[0].result };
});
const issues = (part, label) => of("observation", part, (record) => record.label === label)[0].issues;
const refused = (call) => call.dashpot.length === 1 && call.dashpot[0].publisher.stdout !== "";
const names = (list) => list.map((one) => one.name);

const [{ patterns, forms }] = of("filters", "filters");
const tried = calls("filters").map((call, index) => ({ ...forms[index], ...call }));
const ranFor = (pattern) => tried.filter((form) => form.probes.includes(String(Object.keys(patterns).indexOf(pattern))));
const unfiltered = ranFor("none");
const installed = "*dashpot work *";

check("a hook with no `if` runs for every Bash call, so each form reached the shell tool", () => assert.deepEqual(names(unfiltered), names(forms)));
check("the installed pattern ran the hook for every form that changes Issue work", () => {
  const ran = names(ranFor(installed));
  for (const form of forms.filter((one) => one.changes)) assert(ran.includes(form.name), form.name);
});
check("a pattern without a leading `*`, or with a blank after it, misses some of them", () => {
  for (const pattern of ["dashpot work *", "uv run dashpot work *", "* dashpot work *"]) assert(ranFor(pattern).filter((form) => form.changes).length < forms.filter((form) => form.changes).length, pattern);
});
check("the installed pattern ran for no plain command, pipeline, list, variable or here-document, nor for `dashpot worktree`", () => {
  const ran = names(ranFor(installed));
  for (const name of ["simple", "pipeline", "list", "variable", "bare variable", "heredoc", "heredoc naming it", "another dashpot command"]) assert(names(forms).includes(name) && !ran.includes(name), name);
});
check("it also ran for a mention, and for a substitution, backticks, a loop and a function that name no such command", () => {
  const ran = names(ranFor(installed));
  for (const name of ["work show", "echo of it", "grep for it", "commit message", "commit message in a heredoc", "substitution", "backticks", "loop", "function"]) assert(ran.includes(name), name);
});

const [integration] = of("installed", "installed");
check("integrate installed one conditional PreToolUse handler beside the one there, and --remove took only its own", () => {
  const [theirs, ours, ...rest] = integration.hooks.PreToolUse;
  assert.deepEqual(rest, []);
  assert.equal(ours.matcher, "Bash");
  assert.equal(ours.hooks[0].if, `Bash(${installed})`);
  assert(integration.status.some((line) => line.includes("PreToolUse(Bash)")));
  assert.deepEqual(of("removed", "installed")[0].hooks, { PreToolUse: [theirs] });
});
const child = calls("installed", "child");
const grandchild = calls("installed", "grandchild");
const background = calls("installed", "background-child");
const main = ["lead-start", "lead-stop", "agent-session"].flatMap((label) => calls("installed", label));
check("a sub-agent's hook input names it, a nested and a background one's too, and the main session's names none", () => {
  const [first] = new Set(child.map((call) => call.payload.agent_id));
  const [nested] = new Set(grandchild.map((call) => call.payload.agent_id));
  const [behind] = new Set(background.map((call) => call.payload.agent_id));
  assert(first && nested && behind && new Set([first, nested, behind]).size === 3);
  for (const call of main) assert(!call.keys.includes("agent_id"), call.command);
});
check("a session started with --agent has an agent_type and no agent_id", () => {
  for (const call of calls("installed", "agent-session")) assert.equal(call.payload.agent_type, "fixture-agent");
});
const changes = /dashpot work (start|stop|relocate|assign|unassign|forget-subagents)/;
check("every changing command of a sub-agent, a nested one and a background one was refused, and never ran", () => {
  const asked = [...child, ...grandchild, ...background].filter((call) => changes.test(call.command) && !/^(echo|git)/.test(call.command));
  assert.equal(asked.length, 11);
  assert.equal(new Set(asked.map((call) => call.command.match(changes)[1])).size, 6);
  for (const call of asked) {
    assert(refused(call), call.command);
    const { permissionDecision, permissionDecisionReason } = JSON.parse(call.dashpot[0].publisher.stdout).hookSpecificOutput;
    assert.equal(permissionDecision, "deny");
    // What the model is shown: an error naming the hook, then the reason whole.
    assert.deepEqual([call.result.isError, call.result.text], [true, `PreToolUse:Bash hook error: ${permissionDecisionReason}`]);
  }
});
check("their work show and mere mentions ran, and the hook did not run for their other calls", () => {
  const others = [...child, ...grandchild, ...background].filter((call) => !refused(call));
  const message = forms.find((form) => form.name === "commit message in a heredoc").command;
  assert.deepEqual(others.map((call) => call.command), ["dashpot work show", "echo 'dashpot work stop'", "git log --grep 'dashpot work stop'", message, "true", "echo $HOME", "dashpot work show", "dashpot work show"]);
  for (const call of others) assert.equal(call.result.isError, false, call.command);
  for (const call of others) assert.equal(call.dashpot.length, ["true", "echo $HOME"].includes(call.command) ? 0 : 1, call.command);
});
check("the main session's own commands ran, with --agent too", () => {
  assert.equal(main.length, 8);
  for (const call of main) assert(call.dashpot.length === 1 && !refused(call) && !call.result.isError, call.command);
});
check("the Issue work outlived the sub-agents' commands and ended with the main session's", () => {
  assert.deepEqual(issues("installed", "started"), ["I_fixture_1"]);
  assert.deepEqual(issues("installed", "after the sub-agents"), ["I_fixture_1"]);
  assert.deepEqual(issues("installed", "after the lead's own stop"), []);
});
check("every publisher run succeeded and wrote no error", () => {
  for (const { publisher } of of("hook", "installed", (record) => record.publisher)) assert.deepEqual([publisher.status, publisher.stderr], [0, ""]);
});
check("where the hook fails, prints no JSON or outlives its timeout, the command goes ahead", () => {
  for (const fails of ["error", "garbage", "hang"]) {
    const part = `failing-${fails}`;
    const [call] = calls(part, "failing-child");
    assert.deepEqual(call.dashpot.map((record) => record.fails), [fails]);
    assert.deepEqual([call.result.isError, call.result.text], [false, "stopped work on issue-3"]);
    assert.deepEqual([issues(part, "started"), issues(part, "after the sub-agent")], [["I_fixture_3"], []]);
  }
});
check("a cd to the session's own directory is gone from the command the hook is given, and any other cd is not", () => {
  const own = child.find((call) => call.command.startsWith("cd $ROOT/repository && "));
  assert.equal(own.payload.tool_input.command, "uv run dashpot work stop");
  const other = tried.find((form) => form.name === "after cd");
  assert.equal(other.payload.tool_input.command, other.command);
});
const cost = Object.fromEntries(of("cost", "cost").map((record) => [record.name, record]));
check("the answer takes well under the 200 ms target of ADR 0190", () => {
  assert.equal(Object.keys(cost).length, 4);
  for (const { name, runs, medianMs } of Object.values(cost)) assert(runs === 40 && medianMs < 100, name);
});
for (const { name, medianMs, p90Ms } of Object.values(cost)) console.log(`note - ${name}: median ${medianMs} ms, 90th percentile ${p90Ms} ms`);
