// Independent verifier for a Claude Code 279 experiment trace.
// Checks the recorded hook, shell, metadata-file and transcript evidence
// against the claims for 2.1.285 and for 2.1.358, without importing the runner
// or publisher: what SubagentStart and SubagentStop carry, what their `cwd`
// means, that a sub-agent's change of directory reaches no hook, and, for
// 2.1.358, which source names the Worktree a sub-agent touches and the agent
// that started it.
//
// Usage: node verify.mjs <trace.jsonl[.gz]> [--strict]
//
// The trace's first record names its release. A retained source that has
// changed since the run is reported, and fails only under --strict.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";

const here = path.dirname(fileURLToPath(import.meta.url));
const strict = process.argv.includes("--strict");
const [tracePath] = process.argv.slice(2).filter((argument) => argument !== "--strict");
assert(tracePath, "Pass the trace's path");
const raw = readFileSync(tracePath);
const records = (tracePath.endsWith(".gz") ? gunzipSync(raw) : raw).toString("utf8").trim().split("\n").map((line) => JSON.parse(line));
const environment = records[0];
assert.equal(environment.kind, "environment");
const release = environment.version.replace(" (Claude Code)", "");
assert(["2.1.285", "2.1.358"].includes(release), `claims are recorded for 2.1.285 and 2.1.358, not ${release}`);
const is358 = release === "2.1.358";
assert(!records.some((record) => record.kind === "server.error"), "the fixture servers raised no error");

const within = (name) => {
  const start = records.findIndex((record) => record.kind === "scenario" && record.name === name);
  assert(start !== -1, `scenario ${name} ran`);
  const next = records.findIndex((record, index) => index > start && record.kind === "scenario");
  return records.slice(start + 1, next === -1 ? undefined : next);
};
const hooks = (from, event) => from.filter((record) => record.kind === "hook" && (!event || record.event === event));
const hooksOf = (from, agent) => hooks(from).filter((hook) => hook.payload.agent_id === agent);
const command = (from, label) => {
  const found = from.filter((record) => record.kind === "command" && record.phase === "start" && record.label === label);
  assert.equal(found.length, 1, `one ${label} command`);
  return found[0];
};
const ROOT = "$ROOT/repository";
const NESTED = `${ROOT}/nested`;
const SIBLING = "$ROOT/repository.worktrees/sibling";
const START_KEYS = ["session_id", "transcript_path", "cwd", "prompt_id", "agent_id", "agent_type", "hook_event_name"];
const STOP_KEYS = ["session_id", "transcript_path", "cwd", "prompt_id", "permission_mode", "agent_id", "agent_type", "effort",
  "hook_event_name", "stop_hook_active", "agent_transcript_path", "last_assistant_message", "background_tasks", "session_crons",
  ...(is358 ? ["model", "context_window"] : [])];

// One sub-agent per scenario: its Start and Stop carry the listed keys, the
// parent's session, one agent id, and the same `cwd`; every hook the
// sub-agent's tool calls fire carries that id and that `cwd` too.
const subagent = (name, expectedCwd) => {
  const scope = within(name);
  const [start] = hooks(scope, "SubagentStart");
  const stops = hooks(scope, "SubagentStop");
  assert.equal(hooks(scope, "SubagentStart").length, 1, `${name}: one SubagentStart`);
  assert.equal(stops.length, 1, `${name}: one SubagentStop`);
  const [stop] = stops;
  assert.deepEqual([...start.payloadKeys].sort(), [...START_KEYS].sort(), `${name}: SubagentStart keys`);
  assert.deepEqual([...stop.payloadKeys].sort(), [...STOP_KEYS].sort(), `${name}: SubagentStop keys`);
  const session = hooks(scope, "SessionStart")[0].payload.session_id;
  const agent = start.payload.agent_id;
  assert(agent, `${name}: the sub-agent has an id`);
  for (const hook of [start, stop]) {
    assert.equal(hook.payload.session_id, session, `${name}: ${hook.event} carries the parent's session`);
    assert.equal(hook.payload.agent_id, agent, `${name}: ${hook.event} names the sub-agent`);
    assert.equal(hook.payload.cwd, expectedCwd, `${name}: ${hook.event} cwd`);
  }
  const tools = hooksOf(scope, agent).filter((hook) => /ToolUse$/.test(hook.event));
  assert(tools.length >= 2, `${name}: the sub-agent's tool hooks carry its id`);
  for (const hook of tools) assert.equal(hook.payload.cwd, expectedCwd, `${name}: sub-agent ${hook.event} cwd`);
  assert(!hooks(scope, "CwdChanged").some((hook) => hook.payload.agent_id), `${name}: no CwdChanged names a sub-agent`);
  return { scope, agent, tools };
};

// The parent at its launch directory: the sub-agent's `cd X && cmd` runs in X,
// but every hook of its keeps the parent's cwd, and the next call is back.
for (const [name, prefix] of [["parent-root", "child"], ["parent-bg", "child-bg"]]) {
  const { scope } = subagent(name, ROOT);
  assert.equal(command(scope, `${prefix}-start`).cwd, ROOT);
  assert.equal(command(scope, `${prefix}-after-cd`).cwd, SIBLING, `${name}: the command after cd ran in the sibling`);
  assert.equal(command(scope, `${prefix}-next`).cwd, ROOT, `${name}: the next command is back at the parent's cwd`);
  assert(!hooks(scope, "CwdChanged").length, `${name}: no CwdChanged`);
}
// A standalone `cd` in a sub-agent neither persists nor fires CwdChanged.
{
  const { scope } = subagent("parent-child-cd-alone", ROOT);
  assert.equal(command(scope, "child-after-cd-nested").cwd, ROOT);
  assert.equal(command(scope, "child-after-cd-sibling").cwd, ROOT);
  assert(!hooks(scope, "CwdChanged").length, "no CwdChanged for a sub-agent's cd");
}
// The parent's own persisting `cd` moves the cwd the sub-agent inherits.
{
  const { scope } = subagent("parent-cd-nested", NESTED);
  const [changed] = hooks(scope, "CwdChanged");
  assert.equal(changed.payload.old_cwd, ROOT);
  assert.equal(changed.payload.new_cwd, NESTED);
  assert.equal(command(scope, "child").cwd, NESTED);
}
// A `cd` outside the project is reset: CwdChanged names the target, but the
// hook cwd, the sub-agent's cwd, and its shell stay at the launch directory.
{
  const { scope } = subagent("parent-cd-sibling", ROOT);
  const changed = hooks(scope, "CwdChanged");
  assert.equal(changed.length, 1, "one CwdChanged, none for the reset");
  assert.equal(changed[0].payload.new_cwd, SIBLING);
  assert.equal(changed[0].payload.cwd, ROOT);
  assert.equal(command(scope, "parent-sibling").cwd, ROOT);
  assert.equal(command(scope, "child").cwd, ROOT);
}
// EnterWorktree moves the parent, and the sub-agent spawned after it.
{
  const { scope } = subagent("parent-enter", SIBLING);
  assert.equal(command(scope, "child").cwd, SIBLING);
}
// A sub-agent isolated by the Agent tool has a cwd of its own.
{
  const { scope, agent } = subagent("parent-isolated", `${ROOT}/.claude/worktrees/agent-${agentOf("parent-isolated")}`);
  assert.equal(command(scope, "child").cwd, `${ROOT}/.claude/worktrees/agent-${agent}`);
}
function agentOf(name) {
  return hooks(within(name), "SubagentStart")[0].payload.agent_id;
}

if (is358) verify358();
const drifted = Object.entries(environment.sourceSHA256).filter(([name, hash]) => createHash("sha256").update(readFileSync(path.join(here, name))).digest("hex") !== hash).map(([name]) => name);
if (drifted.length) console.log(`note - runner or verifier changed since this trace was recorded: ${drifted.join(", ")}`);
assert(!(strict && drifted.length), "--strict: retained sources differ from the run's");
console.log(`Verified ${records.length} records against the ${release} claims.`);

function verify358() {
  const MANAGED = `${ROOT}/.claude/worktrees/managed`;
  const MODES = ["print-auto", "interactive", "interactive-auto", "bg"];
  const all = hooks(records);
  const of = (from, kind) => from.filter((record) => record.kind === kind);
  const agents = (from) => [...new Set(hooks(from, "SubagentStart").map((hook) => hook.payload.agent_id))];
  const calls = (from, agent) => hooksOf(from, agent).filter((hook) => /ToolUse/.test(hook.event));
  const outcomes = (from, label, tool) => of(from, "model.request").filter((record) => record.label === label && record.outcome?.tool === tool).map((record) => record.outcome);
  const metadataOf = (from, agent) => of(from, "metadata").filter((record) => record.agent === agent);
  const shell = (from, label) => command(from, label).cwd;

  // The run itself: every scenario passed, nothing outlived it, and the trace
  // holds no value of a `description`.
  assert.deepEqual(of(records, "scenario.end").map((record) => record.name), environment.scenarios, "every scenario ended");
  assert.equal(environment.scenarios.length, 26, "the run was not a subset");
  for (const end of of(records, "scenario.end")) assert(end.ok, `${end.name}: ${end.error}`);
  assert.deepEqual(records.at(-1).remaining, [], "no fixture process outlived the run");
  assert(!of(records, "model.request").some((record) => record.unavailable), "every tool a scenario calls was offered");
  const text = JSON.stringify(records);
  assert(!/description\\*"\s*:/.test(text), "no description value is retained, quoted output included");
  assert(!/Fixture child|Fixture grandchild|\/home\/|-home-|\/Users\/|sk-ant|gh[po]_/.test(text), "no task text, home path or token is retained");
  for (const event of ["CwdChanged", "PreToolUse", "PostToolUse", "PostToolUseFailure", "SubagentStart", "SubagentStop"]) assert(environment.hookEvents.includes(event), `${event} was subscribed to`);
  // Each scenario ran in the mode it stands for.
  for (const { name } of of(records, "scenario")) {
    const scope = within(name);
    const modes = new Set(hooks(scope).map((hook) => hook.payload.permission_mode).filter(Boolean));
    assert.deepEqual([...modes], [name.endsWith("-auto") ? "auto" : "bypassPermissions"], `${name}: permission mode`);
    const [launch] = of(scope, "action.claude");
    if (name === "bg") assert.equal(launch.args[0], "--bg");
    else if (name.startsWith("interactive")) assert(!launch, `${name} ran on a pseudo-terminal, not as a printed turn`);
    else assert.equal(launch.args[0], "-p", `${name} was headless`);
  }

  // Placement. Every hook of every sub-agent, in every launch mode, carries
  // the directory that sub-agent started in, whatever it did since.
  for (const { name } of of(records, "scenario")) {
    const scope = within(name);
    for (const agent of agents(scope)) {
      const mine = hooksOf(scope, agent);
      for (const hook of mine.filter((record) => record.event === "SubagentStart")) assert.deepEqual([...hook.payloadKeys].sort(), [...START_KEYS].sort(), `${name}: SubagentStart keys`);
      assert.equal(new Set(mine.map((hook) => hook.payload.cwd)).size, 1, `${name}: ${agent} reports one cwd throughout`);
      assert(!mine.some((hook) => hook.event === "CwdChanged"), `${name}: no CwdChanged names a sub-agent`);
      assert(calls(scope, agent).length || name === "parent-interim", `${name}: tool hooks name ${agent}`);
    }
  }
  for (const mode of MODES) {
    const scope = within(mode);
    assert.equal(agents(scope).length, 2, `${mode}: a sub-agent and the one it started`);
    const [child] = agents(scope);
    assert.equal(shell(scope, `${mode}-child`), ROOT);
    assert.equal(shell(scope, `${mode}-child-cd`), SIBLING, `${mode}: the command after cd ran in the sibling`);
    const moved = calls(scope, child).filter((hook) => hook.toolInput.label === `${mode}-child-cd`);
    assert.equal(moved.length, 2);
    for (const hook of moved) {
      assert.equal(hook.payload.cwd, ROOT, `${mode}: ${hook.event} of the command that ran in the sibling`);
      assert(hook.toolInput.changesDirectory);
    }
  }
  // A file tool's hooks name the file, so the sibling, beside a cwd that does not.
  {
    const scope = within("parent-files");
    const [agent] = agents(scope);
    for (const tool of ["Read", "Write", "Edit"]) {
      const mine = calls(scope, agent).filter((hook) => hook.payload.tool_name === tool);
      assert.deepEqual(mine.map((hook) => hook.event), ["PreToolUse", "PostToolUse"], `${tool} ran`);
      for (const hook of mine) {
        assert(hook.toolInput.filePath.startsWith(`${SIBLING}/`), `${tool} names the sibling's file`);
        assert.equal(hook.payload.cwd, ROOT, `${tool} hooks keep the start directory`);
      }
    }
  }
  // The Agent tool offers no `cwd` in any mode; one named anyway reaches no
  // hook and moves nothing.
  {
    const schemas = of(records, "model.request").filter((record) => record.schema);
    const common = ["description", "prompt", "subagent_type", "model", "effort", "isolation"];
    const offered = (label) => {
      const found = schemas.find((record) => record.label === label);
      assert(found, `${label} was offered the Agent tool`);
      assert.equal(found.schema.additionalProperties, false);
      return [...found.schema.parameters].sort();
    };
    for (const label of ["parent-root", "child-cd", "print-auto-lead", "print-auto-child"]) assert.deepEqual(offered(label), [...common, "run_in_background"].sort(), label);
    for (const mode of ["interactive", "interactive-auto", "bg"]) for (const who of ["lead", "child"]) assert.deepEqual(offered(`${mode}-${who}`), [...common].sort(), `${mode}-${who}`);
    const { scope } = subagent("parent-cwd", ROOT);
    assert.equal(shell(scope, "child"), ROOT, "the named cwd was not used");
    for (const [name, label] of [["parent-cwd", "parent-cwd"], ...MODES.map((mode) => [mode, `${mode}-child`])]) {
      const from = within(name);
      const named = of(from, "model.request").filter((record) => record.label === label && record.inputKeys?.includes("cwd"));
      assert.equal(named.length, 1, `${name}: the call named a cwd`);
      const results = outcomes(from, label, "Agent");
      assert(results.length && results.every((outcome) => !outcome.isError), `${name}: the call raised no error`);
      if (name !== "parent-cwd") assert.equal(shell(from, `${name}-grandchild`), ROOT, `${name}: the named cwd was not used`);
    }
    for (const hook of all.filter((record) => record.payload.tool_name === "Agent")) assert(!hook.toolInput.keys.includes("cwd"), "no Agent hook shows the named cwd");
  }
  // A main session that enters another Worktree leaves its running sub-agent's cwd
  // where it was, and that sub-agent's next command is refused.
  {
    const { scope, agent } = subagent("parent-moves", ROOT);
    assert.equal(shell(scope, "parent-after-move"), SIBLING);
    assert.equal(command(scope, "child-during-move").cwd, ROOT);
    assert(!of(scope, "command").some((record) => record.label === "child-after-move"), "the command never ran");
    const [refused] = outcomes(scope, "child-stays", "Bash");
    assert(refused.isError && refused.text.includes("This session is isolated in the worktree"));
    assert.equal(calls(scope, agent).filter((hook) => hook.event === "PostToolUseFailure").length, 1);
    // Its files are found below the session's new transcript directory after.
    assert.equal(new Set(metadataOf(scope, agent).map((record) => record.file)).size, 2);
    const paths = hooksOf(scope, agent).map((hook) => hook.payload.transcript_path);
    assert.equal(new Set(paths).size, 2, "its hooks' transcript_path moves with the session");
  }
  // An isolated sub-agent's hooks name its own worktree, which does not hold it.
  {
    const scope = within("parent-isolated-leaves");
    const [agent] = agents(scope);
    const own = `${ROOT}/.claude/worktrees/agent-${agent}`;
    subagentCwd(scope, agent, own);
    assert.equal(shell(scope, "child-isolated-start"), own);
    assert.equal(shell(scope, "child-isolated-cd"), SIBLING, "its command ran in the sibling");
    const wrote = calls(scope, agent).filter((hook) => hook.payload.tool_name === "Write");
    assert.deepEqual(wrote.map((hook) => hook.event), ["PreToolUse", "PostToolUse"]);
    assert(wrote[0].toolInput.filePath.startsWith(`${SIBLING}/`), "it wrote to the sibling");
    const states = metadataOf(scope, agent);
    assert.equal(states[0].values.worktreePath, own);
    assert.equal(states[0].values.spawnedWithWorktree, true);
    assert(!("worktreePath" in states.at(-1).values) && states.at(-1).keys.includes("worktreeCleanlyRemoved"), "a removed worktree's path is dropped");
    const refused = outcomes(scope, "child-isolated", "EnterWorktree");
    assert.equal(refused.length, 2);
    assert(refused.every((outcome) => outcome.isError));
    assert(refused[0].text.includes(MANAGED) && refused[0].text.includes("would not give this agent write access there"));
    assert(refused[1].text.includes("only switch to an existing one under .claude/worktrees/"));
    assert.equal(shell(scope, "child-isolated-entered"), own);
    assert.equal(shell(scope, "child-isolated-after"), own);
  }
  // Nor does EnterWorktree move a sub-agent that shares its parent's
  // directory, be it the main checkout, a linked Worktree or a managed one.
  for (const [name, label, start, refusals, shells] of [
    ["parent-child-enters", "child-enters", ROOT, ["is the repository root, not an isolated worktree", "only switch to an existing one under .claude/worktrees/"], ["child-entered", "child-after-refusal", "parent-after-child"]],
    ["parent-in-worktree", "child-in-worktree", SIBLING, ["is not inside the repository at", "only switch to an existing one under .claude/worktrees/"], ["child-in-worktree", "child-in-managed", "child-back", "parent-stayed"]],
    ["parent-in-managed", "child-from-managed", MANAGED, ["would not give this agent write access there"], ["child-from-managed", "child-in-second", "parent-stayed-managed"]],
  ]) {
    const { scope } = subagent(name, start);
    const refused = outcomes(scope, label, "EnterWorktree");
    assert.equal(refused.length, refusals.length, `${name}: each request was answered`);
    refused.forEach((outcome, index) => assert(outcome.isError && outcome.text.includes(refusals[index]), `${name}: refusal ${index}`));
    for (const each of shells) assert.equal(shell(scope, each), start, each);
  }

  // A shell cannot tell whose it is: the environments are the same variable for
  // variable, and each is a child of the session's one process.
  {
    const scope = within("parent-nested");
    const compared = of(scope, "environment.compare");
    assert.equal(compared.length, 3);
    for (const { one, other, onlyOne, onlyOther, differing, shared } of compared) {
      assert.deepEqual([onlyOne, onlyOther, differing], [[], [], []], `${one} and ${other} differ in nothing`);
      assert(shared > 30);
    }
    const shells = ["lead-env", "child-env", "grandchild-env"].map((label) => command(scope, label));
    const session = hooks(scope, "SessionStart")[0].payload.session_id;
    for (const record of shells) {
      assert.equal(record.env.CLAUDE_CODE_SESSION_ID, session);
      assert.equal(String(record.ancestry[1].pid), record.env.CLAUDE_PID, "the shell's parent is the session's process");
      assert.equal(record.env.CLAUDE_PID, shells[0].env.CLAUDE_PID);
    }
  }

  // Parentage. No start or stop payload names a parent; the metadata file does,
  // and so do the API request headers and the Agent call's own hook.
  assert(!all.some((hook) => hook.payloadKeys.some((key) => /parent/i.test(key))), "no hook payload has a parent field");
  const nestings = [["parent-nested", "foreground"], ["parent-nested-bg", "background"], ["print-auto"], ["interactive"], ["interactive-auto"], ["bg"]];
  for (const [name, shape] of nestings) {
    const scope = within(name);
    const [child, grandchild] = agents(scope);
    assert.equal(agents(scope).length, 2, `${name}: two sub-agents`);
    for (const state of metadataOf(scope, child)) assert(!("parentAgentId" in state.values) && state.values.spawnDepth === 1, `${name}: the main session's own sub-agent names no parent`);
    assert(metadataOf(scope, grandchild).length, `${name}: the nested sub-agent's file was seen`);
    for (const state of metadataOf(scope, grandchild)) {
      assert.equal(state.values.parentAgentId, child, `${name}: the file names the parent`);
      assert.equal(state.values.spawnDepth, 2);
      if (shape) assert.equal(state.values.requestShape, shape);
    }
    const asked = of(scope, "model.request").filter((record) => record.agent === grandchild);
    assert(asked.length && asked.every((record) => record.parentAgent === child), `${name}: the request headers agree`);
    const launched = hooks(scope, "PostToolUse").filter((hook) => hook.startedAgent);
    assert.deepEqual(launched.filter((hook) => hook.startedAgent === grandchild).map((hook) => hook.payload.agent_id), [child], `${name}: the Agent call's hook names both`);
    assert.deepEqual(launched.filter((hook) => hook.startedAgent === child).map((hook) => hook.payload.agent_id), [undefined]);
  }
  // For one started in the foreground that hook comes only once the child has
  // stopped, and for one in the background before, in every mode.
  const shapes = {};
  for (const { name } of of(records, "scenario")) {
    const scope = within(name);
    for (const agent of agents(scope)) {
      const launch = scope.findIndex((record) => record.startedAgent === agent);
      const stop = scope.findIndex((record) => record.event === "SubagentStop" && record.payload.agent_id === agent);
      if (stop === -1) { assert.equal(name, "parent-stops", `${name}: ${agent} stopped`); continue; }
      const { requestShape: shape, toolUseId } = metadataOf(scope, agent)[0].values;
      assert.equal(toolUseId, scope[launch]?.payload.tool_use_id, `${name}: the file names the call that launched ${agent}`);
      assert(launch !== -1 && ["foreground", "background"].includes(shape), `${name}: ${agent} was launched`);
      assert.equal(launch > stop, shape === "foreground", `${name}: the hook of a ${shape} launch`);
      (shapes[name] ??= []).push(shape);
    }
  }
  // An Agent call that asks for neither runs in the background, except a
  // headless sub-agent's own.
  assert.deepEqual(MODES.map((mode) => shapes[mode]), [["background", "foreground"], ...Array(3).fill(["background", "background"])]);
  // The file is missing at a first SubagentStart, which it waits for, and
  // there at every later hook, a resumption's start included.
  const started = new Set();
  for (const hook of all.filter((record) => record.payload.agent_id)) {
    const agent = hook.payload.agent_id;
    const first = hook.event === "SubagentStart" && !started.has(agent);
    started.add(agent);
    if (first) assert.equal(hook.metadata.error, "ENOENT", `${agent}: no file at its first start`);
    else assert(!hook.metadata.error, `${agent}: the file is there at ${hook.event}`);
  }
  {
    const waited = hooks(within("parent-waits"), "SubagentStart");
    assert.equal(waited.length, 2, "one in the foreground and one in the background");
    for (const hook of waited) {
      assert(hook.waitedMs >= 3000, "the hook waited three seconds");
      assert.equal(hook.metadata.error, "ENOENT", "and the file was not written meanwhile");
    }
  }
  // Who started it never changes; whether it finished says only that a turn did.
  for (const agent of new Set(of(records, "metadata").map((record) => record.agent))) {
    const states = of(records, "metadata").filter((record) => record.agent === agent);
    assert(!states.some((state) => state.error), `${agent}: never read part-written`);
    for (const key of ["parentAgentId", "spawnDepth", "toolUseId", "agentType"]) assert.equal(new Set(states.map((state) => state.values[key])).size, 1, `${agent}: ${key} is stable`);
  }
  const finishes = (name) => {
    const scope = within(name);
    assert.equal(agents(scope).length, 1, `${name}: one sub-agent`);
    return metadataOf(scope, agents(scope)[0]).map((record) => record.values.finished ?? false);
  };
  assert.deepEqual(finishes("parent-resumes"), [false, true, false, true, false, true], "a resumption, in this process or the next, unsets finished");
  assert.deepEqual(finishes("parent-interim"), [false, true, false, true], "an interim SubagentStop sets finished");
  {
    const scope = within("parent-interim");
    const done = scope.findIndex((record) => record.kind === "metadata" && record.values.finished);
    assert(done < scope.findIndex((record) => record.label === "child-background" && record.phase === "end"), "finished was set while its background command ran");
  }
  {
    const scope = within("parent-stops");
    const stopped = outcomes(scope, "parent-stops", "TaskStop");
    assert(stopped.length === 1 && !stopped[0].isError, "TaskStop succeeded");
    assert.equal(shell(scope, "child-held"), ROOT);
    assert(!of(scope, "command").some((record) => record.label === "child-held" && record.phase === "end"), "the sub-agent was stopped mid-command");
    assert(shell(scope, "parent-after-stop"), "the session went on");
    assert.deepEqual(finishes("parent-stops"), [false], "TaskStop leaves the file as it was");
    assert.equal(hooks(scope, "SubagentStop").length, 0, "TaskStop fires no SubagentStop");
  }
  // Who resumes a nested sub-agent does not change the parent the file names,
  // though the request headers then name the one that resumed it.
  {
    const scope = within("parent-nested-resumes");
    const [child, nested] = agents(scope);
    assert.equal(agents(scope).length, 2);
    assert.equal(hooks(scope, "SubagentStart").filter((hook) => hook.payload.agent_id === nested).length, 3, "started once and resumed twice");
    const states = metadataOf(scope, nested);
    assert.deepEqual(states.map((state) => state.values.finished ?? false), [false, true, false, true, false, true]);
    for (const state of states) assert.deepEqual([state.values.parentAgentId, state.values.spawnDepth], [child, 2]);
    const parents = (label) => [...new Set(of(scope, "model.request").filter((record) => record.label === label && record.agent === nested).map((record) => record.parentAgent))];
    assert.deepEqual(parents("grandchild-by-child"), [child]);
    assert.deepEqual(parents("grandchild-by-main"), [null], "the main session has no agent id");
  }

  // The transcript's time moves with each message, and not during a command.
  {
    const scope = within("parent-transcript");
    const writes = of(scope, "transcript").map((record) => record.modified);
    assert(writes.length >= 3, "the transcript grew during the run");
    const start = command(scope, "child-long").receiptTime;
    const end = of(scope, "command").find((record) => record.label === "child-long" && record.phase === "end").receiptTime;
    assert(end - start >= 8000);
    assert(!writes.some((time) => time > start && time < end), "nothing was written while the command ran");
    assert(writes.some((time) => time >= end), "and it was after");
  }
}
function subagentCwd(scope, agent, expected) {
  const mine = hooksOf(scope, agent);
  assert(mine.some((hook) => hook.event === "SubagentStart") && mine.some((hook) => hook.event === "SubagentStop"));
  for (const hook of mine) assert.equal(hook.payload.cwd, expected, `${hook.event} cwd`);
}
