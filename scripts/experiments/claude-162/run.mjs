// Real-adapter acceptance run for Issue #162: Claude Code clients and
// supervised background sessions through Dashpot's shared runtime model (ADR 0067).
// Drives a pinned Claude Code binary against a loopback Messages API fixture
// with an isolated configuration directory. Every hook event goes to this
// checkout's real Claude Code publisher, subscribed exactly as `dashpot
// integrate claude-code` subscribes it, and the sessions' shells run this
// checkout's `dashpot work` commands, as the Issue-work skill does. Between
// steps the runner records what `dashpot --json` observes. The trace is
// metadata only; the runner asserts only what it needs to keep going, and
// the independent verifier checks the trace against the recorded claims.
//
// Usage: TMPDIR=<private dir> node run.mjs <absolute claude binary> [expected version]
// SPIKE_IDLE_MINUTES=<n> runs the idle-eviction scenario instead, waiting up
// to n minutes for the supervisor to retire an idle bound session.
// SPIKE_SESSION_ENDS=1 runs the session-ends scenario instead (#530): what
// each way a session can end publishes, and whether and when the supervisor
// brings a background session back.
// SPIKE_BACKGROUND_LEAD_MINUTES=<n> runs the background-Lead scenario instead
// (#937): two bound sessions whose turn ends while their sub-agent has n minutes
// of work left, one by many short commands and one by a single long command,
// beside an idle one, after two more whose process is signalled while their
// sub-agent works.
// SPIKE_ATTACH_CLIENTS=1 runs the attach-clients scenario instead (#702):
// several `claude attach` clients on one bound background session, each typing
// turns, leaving and coming back.
// SPIKE_LANGUAGE_SERVER=1 runs the language-server scenario instead (#697):
// what becomes of a language server a terminal session started in a Worktree
// once the session leaves it, and once the session ends.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { spawn, spawnSync, execFile, execFileSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "./ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
// The trace scrubs the fixture's parent directory, and its truncated forms down
// to `shortestCut` characters, by name. A shared temporary directory's short
// path would garble it, and one below that length leaves the scrub a pattern
// that matches everywhere (#721).
const shortestCut = 5;
const ownTmpdir = process.env.TMPDIR ? path.resolve(process.env.TMPDIR) : null;
assert(ownTmpdir && !["/tmp", "/var/tmp", "/dev/shm"].includes(ownTmpdir) && ownTmpdir.length >= shortestCut,
  `Set TMPDIR to a private directory whose path has at least ${shortestCut} characters, not to a system temporary directory itself`);
const root = mkdtempSync(path.join(ownTmpdir, "dashpot-claude-162-"));
console.log(`Isolated fixture: ${root}`);
// The Repository's main Worktree, a sibling linked Worktree where Dashpot
// creates Issue Worktrees, and a linked Worktree nested inside the main one,
// which a persistent shell `cd` reaches without leaving the project.
const fixture = path.join(root, "repository");
const sibling = path.join(root, "repository.worktrees", "sibling");
const nested = path.join(fixture, "nested");
// A sibling no other scenario uses, for asking ExitWorktree to remove a
// Worktree the session entered by path.
const disposable = path.join(root, "repository.worktrees", "disposable");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// The retained stream names the disposable fixture root, its parent, this
// directory, the checkout, and the operator's home by placeholder, the parent
// even where a tool result cut short ends partway through it or where Claude
// Code names a project directory after it (#701).
const tmpParent = path.dirname(root);
const dashedParent = tmpParent.replace(/[^A-Za-z0-9]/g, "-");
const cutParent = new RegExp(`(?:${[tmpParent, dashedParent].flatMap((parent) => Array.from({ length: parent.length - shortestCut + 1 }, (_, index) => parent.slice(0, parent.length - index)))
  .map((prefix) => prefix.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})(?=")`, "g");
const retained = (text) => text.replaceAll(root, "$ROOT").replaceAll(tmpParent, "$TMPDIR").replace(cutParent, "$TMPDIR")
  .replaceAll(dashedParent, "$TMPDIR")
  .replaceAll(here, "$EXPERIMENT").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const binary = process.argv[2];
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Claude Code binary");
const expectedVersion = process.argv[3] ?? "2.1.358";
const idleMinutes = Number(process.env.SPIKE_IDLE_MINUTES ?? 0);
const sessionEnds = process.env.SPIKE_SESSION_ENDS === "1";
const backgroundLeadMinutes = Number(process.env.SPIKE_BACKGROUND_LEAD_MINUTES ?? 0);
const attachClients = process.env.SPIKE_ATTACH_CLIENTS === "1";
const languageServer = process.env.SPIKE_LANGUAGE_SERVER === "1";
assert([idleMinutes > 0, sessionEnds, backgroundLeadMinutes > 0, attachClients, languageServer].filter(Boolean).length <= 1, "Choose one scenario for a run");
const dashpot = path.join(checkout, ".venv", "bin", "dashpot");
const publisher = path.join(checkout, ".venv", "bin", "dashpot-claude-code-hook");
const python = path.join(checkout, ".venv", "bin", "python");

// Every process above the runner is outside the fixture. A Claude Code
// session among them would be the host Dashpot finds for any fixture process
// it does not recognise, so the runner refuses to start below one.
const above = ancestry(process.ppid, 64, 1);
const host = above.find((entry) => entry.comm === "claude" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!host, `Run this outside every Claude Code session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);
// Clients start through a launcher named `claude`, as a person's do, so the
// process Dashpot recognises as their host is named as it is in use.
const launcherDirectory = path.join(root, "bin");
mkdirSync(launcherDirectory);
const launcher = path.join(launcherDirectory, "claude");
symlinkSync(binary, launcher);
const env = {
  PATH: `${launcherDirectory}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  TMPDIR: path.join(root, "tmp"),
  CLAUDE_CONFIG_DIR: path.join(root, "claude-config"),
  ANTHROPIC_API_KEY: "fixture-unused",
  DISABLE_AUTOUPDATER: "1",
  DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1",
  DISABLE_BUG_COMMAND: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
  TERM: "dumb",
  // Ancestry walks from hooks and shells end at this runner.
  SPIKE_STOP_PID: String(process.pid),
  SPIKE_DASHPOT: dashpot,
  SPIKE_PUBLISHER: publisher,
};
for (const dir of [fixture, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME,
  env.XDG_STATE_HOME, env.TMPDIR, env.CLAUDE_CONFIG_DIR]) mkdirSync(dir, { recursive: true });
const version = execFileSync(binary, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);

// A Dashpot Project with a markdown Issue Source, one Issue per scenario that
// binds work, so no scenario's run is another's.
const issues = Array.from({ length: sessionEnds ? 21 : backgroundLeadMinutes ? 9 : 7 }, (_, index) => `issue-${index + 1}`);
mkdirSync(path.join(fixture, ".dashpot"), { recursive: true });
mkdirSync(path.join(fixture, "issues"), { recursive: true });
writeFileSync(path.join(fixture, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "Fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
issues.forEach((reference, index) => {
  const number = index + 1;
  const front = { id: `I_fixture_${number}`, number, reference, state: "open", stateReason: null, labels: [], assignees: [], author: "fixture",
    relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null,
    createdAt: "2026-10-01T00:00:00Z", updatedAt: "2026-10-01T00:00:00Z", closedAt: null };
  writeFileSync(path.join(fixture, "issues", `${reference}.md`), `---\n${JSON.stringify(front)}\n---\n# Fixture Issue ${number}\n\nBody.\n`);
});
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
writeFileSync(path.join(fixture, ".git", "info", "exclude"), "/nested/\n/.claude/\n");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");
git("worktree", "add", "-b", "sibling", sibling);
git("worktree", "add", "-b", "nested", nested);
git("worktree", "add", "-b", "disposable", disposable);

const listen = async (handler) => {
  const server = http.createServer(async (req, res) => {
    try { await handler(req, res); } catch (error) {
      trace("server.error", { path: req.url, error: String(error?.stack ?? error) });
      if (!res.headersSent) res.writeHead(500);
      res.end();
    }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return { server, url: `http://127.0.0.1:${server.address().port}` };
};
const body = async (req) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  return raw ? JSON.parse(raw) : {};
};
const sink = await listen(async (req, res) => {
  const url = new URL(req.url, "http://fixture");
  const record = await body(req);
  if (record.env) delete record.env.CLAUDE_CODE_MESSAGING_TOKEN;
  trace(url.pathname === "/hook" ? "hook" : "command", record);
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

// The fixture model: a `SPIKE:<label>` text in the latest user turn selects a
// fixed tool sequence, and the turn ends once every step has a tool result.
// A step whose tool Claude Code defers, as 2.1.358 defers EnterWorktree and
// ExitWorktree, is preceded by the ToolSearch call that loads it, as a model
// reading the deferred-tool list makes; that call is not a step.
const commandScript = path.join(here, "command.mjs");
const bash = (command) => ({ tool: "Bash", input: { command, description: "Fixture step" } });
const report = (label, hold = 200) => bash(`node ${commandScript} ${label} ${hold}`);
const work = (label, ...args) => bash(`node ${commandScript} ${label} -- work ${args.join(" ")}`);
const enter = (input) => ({ tool: "EnterWorktree", input });
const exit = (action) => ({ tool: "ExitWorktree", input: { action } });
const delegate = (child, extra = {}) => ({ tool: "Agent", input: { description: `Fixture ${child}`, prompt: `SPIKE:${child}`, subagent_type: "general-purpose", ...extra } });
const sequences = {
  "unbound-move": [enter({ path: sibling }), report("unbound-entered"), exit("keep"), report("unbound-returned")],
  "bind-1": [work("c1-start", "start", "issue-1"), work("c1-show-main", "show")],
  "enter-sibling": [enter({ path: sibling }), work("c1-show-sibling", "show")],
  "exit-keep": [exit("keep"), work("c1-show-returned", "show")],
  "delegate-bg": [delegate("child-hold", { run_in_background: true })],
  "child-hold": [report("child-hold", 8000)],
  "bind-2-cd": [work("c2-start", "start", "issue-2"), bash(`cd ${nested}`), work("c2-show-nested", "show")],
  "bind-7-cd": [work("c4-start", "start", "issue-7"), bash(`cd ${nested}`), report("c4-in-nested")],
  "enter-nested": [enter({ path: nested }), work("c4-show-entered", "show")],
  "rebind-2": [work("c2-start-nested", "start", "issue-2"), work("c2-show-rebound", "show")],
  "managed-remove": [work("c3-start", "start", "issue-3"), enter({ name: "managed" }), work("c3-show-managed", "show"), exit("remove"), work("c3-show-removed", "show")],
  "path-remove": [enter({ path: disposable }), exit("remove"), report("c3-after-path-remove"), exit("keep"), report("c3-after-keep")],
  "background-carry": [work("w1-start", "start", "issue-1"), enter({ path: sibling }), work("w1-show-sibling", "show")],
  "background-bound": [work("w2-start", "start", "issue-4"), work("w2-show", "show")],
  "background-plain": [report("w3")],
  "after-replace": [work("w1-show-replaced", "show"), report("w1-replaced")],
  "background-respawn": [work("w5-start", "start", "issue-6"), work("w5-show", "show")],
  "after-respawn": [work("w5-show-respawned", "show"), report("w5-respawned")],
  "background-idle": [work("w4-start", "start", "issue-5"), work("w4-show", "show")],
  "after-idle": [work("w4-show-after", "show")],
  // The session-ends sequences: `<name>-bind` binds an Issue of its own.
  "ends-busy": [report("ends-busy", 45000)],
  "ends-nested": [bash(`claude -p SPIKE:ends-nested-launcher --dangerously-skip-permissions --model fixture-model < /dev/null`),
    bash(`${binary} --session-id ${randomUUID()} -p SPIKE:ends-nested-versioned --dangerously-skip-permissions --model fixture-model < /dev/null`)],
  "ends-nested-launcher": [report("ends-nested-launcher")],
  "ends-nested-versioned": [report("ends-nested-versioned")],
};
const endsSessions = ["term", "busy", "kill", "abort", "segv", "ptyhost", "stop", "returned", "moved", "spaced", "quick", "attached", "exit", "typedstop", "clear",
  "unsupervised", "daemon"];
const endsNames = [...endsSessions, "headless", "terminal", "versioned", "resumed"];
endsNames.forEach((name, index) => {
  sequences[`${name}-bind`] = [work(`${name}-start`, "start", `issue-${index + 1}`), ...(name === "moved" ? [enter({ path: sibling })] : []), work(`${name}-show`, "show")];
  sequences[`${name}-after`] = [work(`${name}-show-after`, "show")];
});
// The background-Lead sequences. A Lead binds an Issue, starts a background
// sub-agent and assigns it to another, as the execute-issues skill does, and
// ends its turn. No sub-agent asks for a background command. `many` runs one
// short command after another. `one` runs a single long command, which Claude
// Code moves to the background by itself, so the sub-agent ends its turn and
// waits for it. A sub-agent's last message carries the label of the Lead's next
// turn, so that a Lead its end wakes says so by the command it then runs.
const commandsOf = (count, seconds) => Array.from({ length: count }, () => seconds * 1000);
const leads = {
  killed: { issue: 1, holds: commandsOf(9, 20) },
  terminated: { issue: 2, holds: commandsOf(9, 20) },
  many: { issue: 3, holds: commandsOf(backgroundLeadMinutes, 60) },
  one: { issue: 4, holds: commandsOf(1, backgroundLeadMinutes * 60) },
};
const finalTexts = {};
for (const [name, { issue, holds }] of Object.entries(leads)) {
  sequences[`lead-${name}`] = [work(`lead-${name}-start`, "start", `issue-${issue}`), delegate(`lead-${name}-child`, { run_in_background: true }),
    // `work assign` refuses a sub-agent whose start is not published yet.
    report(`lead-${name}-launched`, 3000),
    ({ agentId }) => work(`lead-${name}-assign`, "assign", `issue-${issue + 5}`, "--worker", agentId, "--worktree", sibling)];
  sequences[`lead-${name}-child`] = holds.map((hold, index) => {
    const step = report(`lead-${name}-child-${index + 1}`, hold);
    return { ...step, input: { ...step.input, timeout: 600000 } };
  });
  finalTexts[`lead-${name}-child`] = `SPIKE:lead-${name}-woken`;
  sequences[`lead-${name}-woken`] = [work(`lead-${name}-show-woken`, "show")];
  sequences[`lead-${name}-after`] = [work(`lead-${name}-show-after`, "show")];
}
// The attach-clients sequences. Each turn's answer is a word of its own, so a
// terminal that shows it shows that turn.
Object.assign(sequences, {
  "shared-bind": [work("shared-start", "start", "issue-1"), work("shared-show-bind", "show")],
  "shared-long": [report("shared-long", 15000)],
  "shared-queued": [work("shared-show-queued", "show")],
});
const sharedTurns = ["from-a", "from-b", "b-alone", "from-c"];
for (const name of sharedTurns) sequences[`shared-${name}`] = [work(`shared-show-${name}`, "show")];
const answerOf = (label) => `ANSWERED-${label}`;
for (const label of [...sharedTurns, "long", "queued"].map((name) => `shared-${name}`)) finalTexts[label] = answerOf(label);
// The language-server sequences, one set for each of the two sessions. The
// extension is no real language's, so only the fixture's server takes it.
const writeFixture = (directory, name) => ({ tool: "Write", input: { file_path: path.join(directory, `${name}.spikelang`), content: "fixture\n" } });
const serverSessions = ["exited", "closed"];
for (const name of serverSessions) {
  sequences[`server-${name}-enter`] = [enter({ path: sibling }), report(`server-${name}-entered`)];
  sequences[`server-${name}-write`] = [writeFixture(sibling, `${name}-sibling`)];
  sequences[`server-${name}-leave`] = [exit("keep"), report(`server-${name}-left`)];
  sequences[`server-${name}-main`] = [writeFixture(fixture, `${name}-main`)];
}
const modelRequests = new Map();
const model = await listen(async (req, res) => {
  const url = new URL(req.url, "http://fixture");
  const payload = await body(req);
  if (!url.pathname.endsWith("/messages")) {
    trace("model.other", { path: url.pathname, method: req.method });
    res.writeHead(404, { "content-type": "application/json" });
    res.end(JSON.stringify({ type: "error", error: { type: "not_found_error", message: "fixture" } }));
    return;
  }
  const messages = payload.messages ?? [];
  let label = null;
  let latestUser = -1;
  messages.forEach((message, index) => {
    if (message.role !== "user") return;
    const parts = typeof message.content === "string" ? [{ type: "text", text: message.content }] : message.content ?? [];
    for (const part of parts) {
      const match = part.type === "text" && part.text?.match(/SPIKE:([a-z0-9-]+)/);
      if (match) { label = match[1]; latestUser = index; }
    }
  });
  const tools = payload.tools?.map((tool) => tool.name) ?? [];
  const later = messages.slice(latestUser + 1);
  const allResults = later.flatMap((message) => Array.isArray(message.content) ? message.content.filter((part) => part.type === "tool_result") : []);
  const searches = later.flatMap((message) => Array.isArray(message.content) ? message.content.filter((part) => part.type === "tool_use" && part.name === "ToolSearch") : []);
  const results = allResults.filter((part) => !searches.some((use) => use.id === part.tool_use_id));
  // The worktree tools' outcomes are evidence; other results stay out of the trace.
  const worktreeOutcomes = later.flatMap((message) => Array.isArray(message.content) ? message.content.filter((part) => part.type === "tool_use" && /Worktree$/.test(part.name)) : [])
    .map((use) => {
      const result = allResults.find((part) => part.tool_use_id === use.id);
      const text = typeof result?.content === "string" ? result.content : result?.content?.map((part) => part.text ?? "").join(" ") ?? "";
      return { tool: use.name, isError: result?.is_error ?? null, text: text.slice(0, 400) };
    });
  const sequence = (label && sequences[label]) || [];
  // What the harness told the model of a background task's end.
  const notices = messages.slice(Math.max(latestUser, 0)).flatMap((message) => typeof message.content === "string" ? [message.content] : (message.content ?? []).map((part) => part.text ?? ""))
    .flatMap((text) => [...text.matchAll(/<task-notification>[\s\S]*?<status>([^<]*)<\/status>/g)].map((match) => match[1]));
  let step = sequence[results.length];
  if (typeof step === "function") step = step({ agentId: JSON.stringify(results.map((part) => part.content)).match(/agentId: ([A-Za-z0-9_-]+)/)?.[1] });
  const count = (modelRequests.get(label ?? "none") ?? 0) + 1;
  modelRequests.set(label ?? "none", count);
  const load = step && !tools.includes(step.tool) && tools.includes("ToolSearch")
    && !searches.some((use) => use.input?.query === `select:${step.tool}`) ? `select:${step.tool}` : null;
  trace("model.request", { label, step: results.length, tool: step?.tool ?? null, available: step ? tools.includes(step.tool) : null, count,
    toolSearch: load ?? undefined, worktreeOutcomes: worktreeOutcomes.length ? worktreeOutcomes : undefined, notices: notices.length ? notices : undefined,
    // Only what a failed call's result opens with.
    failures: results.some((part) => part.is_error) ? results.filter((part) => part.is_error).map((part) => JSON.stringify(part.content ?? "").slice(0, 200)) : undefined,
    movedAfter: JSON.stringify(results.map((part) => part.content)).match(/Command was moved to the background \(ID: [^)]*\) after running for (\d+s)/)?.[1] });
  if (!payload.stream) {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model ?? "fixture", content: [{ type: "text", text: "Fixture complete." }],
      stop_reason: "end_turn", stop_sequence: null, usage: { input_tokens: 10, output_tokens: 4 } }));
    return;
  }
  const sse = (event, data) => res.write(`event: ${event}\ndata: ${JSON.stringify({ type: event, ...data })}\n\n`);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse("message_start", { message: { id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model ?? "fixture", content: [], stop_reason: null, stop_sequence: null, usage: { input_tokens: 10, output_tokens: 1 } } });
  if (step && tools.includes(step.tool)) {
    sse("content_block_start", { index: 0, content_block: { type: "tool_use", id: `toolu_${label}_${records.length}`, name: step.tool, input: {} } });
    sse("content_block_delta", { index: 0, delta: { type: "input_json_delta", partial_json: JSON.stringify(step.input) } });
    sse("content_block_stop", { index: 0 });
    sse("message_delta", { delta: { stop_reason: "tool_use", stop_sequence: null }, usage: { output_tokens: 20 } });
  } else if (load) {
    sse("content_block_start", { index: 0, content_block: { type: "tool_use", id: `toolu_search_${records.length}`, name: "ToolSearch", input: {} } });
    sse("content_block_delta", { index: 0, delta: { type: "input_json_delta", partial_json: JSON.stringify({ query: load, max_results: 1 }) } });
    sse("content_block_stop", { index: 0 });
    sse("message_delta", { delta: { stop_reason: "tool_use", stop_sequence: null }, usage: { output_tokens: 20 } });
  } else {
    sse("content_block_start", { index: 0, content_block: { type: "text", text: "" } });
    sse("content_block_delta", { index: 0, delta: { type: "text_delta", text: finalTexts[label] ?? "Fixture complete." } });
    sse("content_block_stop", { index: 0 });
    sse("message_delta", { delta: { stop_reason: "end_turn", stop_sequence: null }, usage: { output_tokens: 4 } });
  }
  sse("message_stop", {});
  res.end();
});
env.ANTHROPIC_BASE_URL = model.url;

// Subscribe the hook exactly as `dashpot integrate claude-code` does, read
// from this checkout's integration, with the wrapper in place of the
// publisher. Only the timeout is the fixture's: the wrapper adds a hop. The
// settings name the loopback gateway too: since 2.1.326 a session replaced
// under a supervisor whose environment lacks it stops with "No LLM gateway"
// instead of starting (#737).
const integration = JSON.parse(execFileSync(python, ["-c",
  "import json; from dashpot.sessions.integrate import integration; c = integration('claude-code'); print(json.dumps({'events': c.events, 'matched': c.matched_events}))"], { encoding: "utf8" }));
const handler = { type: "command", command: `${process.execPath} ${path.join(here, "hook.mjs")}`, timeout: 15 };
const subscriptions = {};
for (const event of integration.events) (subscriptions[event] ??= []).push({ hooks: [handler] });
for (const [event, matcher] of integration.matched) (subscriptions[event] ??= []).push({ matcher, hooks: [handler] });
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, "settings.json"), JSON.stringify({ env: { ANTHROPIC_BASE_URL: env.ANTHROPIC_BASE_URL }, hooks: subscriptions }, null, 2));
// Pre-accept onboarding and trust so neither clients nor background sessions prompt.
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, ".claude.json"), JSON.stringify({
  hasCompletedOnboarding: true, theme: "dark", bypassPermissionsModeAccepted: true,
  customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] },
  projects: Object.fromEntries([fixture, sibling, nested, disposable].map((dir) => [dir, { hasTrustDialogAccepted: true, allowedTools: [] }])),
}, null, 2));

// A plugin that gives Claude Code the fixture's language server, which writes
// its log outside every Worktree. The log's path is on the server's command
// line, and tells its process from any other.
const serverLog = path.join(root, "language-server.jsonl");
const plugin = path.join(root, "plugin");
mkdirSync(path.join(plugin, ".claude-plugin"), { recursive: true });
writeFileSync(path.join(plugin, ".claude-plugin", "plugin.json"), JSON.stringify({ name: "fixture-language", version: "1.0.0", description: "The fixture's language server" }));
writeFileSync(path.join(plugin, ".lsp.json"), JSON.stringify({ spikelang: { command: process.execPath, args: [path.join(here, "language-server.mjs"), serverLog], extensionToLanguage: { ".spikelang": "spikelang" } } }));

const commonArgs = ["--dangerously-skip-permissions", "--model", "fixture-model"];
const claude = async (args, options = {}) => {
  const child = spawn(launcher, args, { cwd: options.cwd ?? fixture, env, stdio: ["ignore", "pipe", "pipe"] });
  let stdout = "";
  let stderr = "";
  child.stdout.on("data", (chunk) => { stdout += chunk; });
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  const timer = setTimeout(() => child.kill("SIGTERM"), options.timeout ?? 60000);
  const [status, signal] = await once(child, "exit");
  clearTimeout(timer);
  trace("action.claude", { args, cwd: options.cwd ?? fixture, pid: child.pid, status, signal, stdout: retained(stdout).slice(-1000), stderr: retained(stderr).slice(-1000) });
  return { status, stdout, stderr };
};
// Every process whose environment names the fixture configuration, or whose
// command line names the fixture's language server log, so the operator's own
// Claude Code sessions are never observed or signalled.
const fixtureProcesses = () => {
  const found = [];
  for (const name of readdirSync("/proc")) {
    if (!/^\d+$/.test(name)) continue;
    let environ;
    let cmdline;
    try { environ = readFileSync(`/proc/${name}/environ`, "utf8"); cmdline = readFileSync(`/proc/${name}/cmdline`, "utf8"); } catch { continue; }
    if (!environ.includes(`CLAUDE_CONFIG_DIR=${env.CLAUDE_CONFIG_DIR}`) && !cmdline.includes(serverLog)) continue;
    try { found.push(describe(Number(name))); } catch {}
  }
  return found;
};
const agentsJSON = async (label, all = false) => {
  const result = await claude(["agents", "--json", ...(all ? ["--all"] : [])], { timeout: 30000 });
  let parsed = null;
  try { parsed = JSON.parse(result.stdout); } catch {}
  const agents = (parsed ?? []).filter((entry) => entry.kind === "background")
    .map(({ id, name, pid, sessionId, state, status, cwd }) => ({ id, name, pid, sessionId, state, status, cwd }));
  // Any session listed beside the background ones, by kind.
  const others = (parsed ?? []).filter((entry) => entry.kind !== "background").map(({ kind, pid, sessionId, cwd }) => ({ kind, pid, sessionId, cwd }));
  trace("agents", { label, all, agents, others });
  return agents;
};
// Each Worktree's Dashpot state files, by name: where hook records and Work
// Stores are, and so whether an ended session's records were removed.
const stateFiles = () => Object.fromEntries([fixture, sibling, nested, disposable, path.join(fixture, ".claude", "worktrees", "managed")].map((worktree) => {
  const directory = path.join(worktree, ".dashpot", "state");
  const files = [];
  const walk = (dir) => {
    let entries;
    try { entries = readdirSync(dir); } catch { return; }
    for (const entry of entries) {
      const full = path.join(dir, entry);
      if (statSync(full).isDirectory()) walk(full); else if (!full.includes(`${path.sep}events${path.sep}`)) files.push(path.relative(directory, full));
    }
  };
  walk(directory);
  return [worktree, files.sort()];
}));
// What a person's dashboard reads: the headless snapshot of the Project.
const observe = (label) => {
  let snapshot = null;
  let error = null;
  try { snapshot = JSON.parse(execFileSync(dashpot, ["--json"], { cwd: fixture, env, encoding: "utf8", timeout: 60000 })); } catch (failure) { error = String(failure).slice(0, 500); }
  const runs = (snapshot?.agentRuns ?? []).map(({ harness, processOrSession, state, observationTarget, issueId, workingDirectory, orphaned }) =>
    ({ harness, processOrSession, state, observationTarget, issueId, workingDirectory, orphaned }));
  const issueRuns = Object.fromEntries(Object.entries(snapshot?.issueRuns ?? {}).filter(([, value]) => value.length));
  const diagnostics = [...(snapshot?.diagnostics ?? []), ...(snapshot?.projects ?? []).flatMap((project) => project.snapshot?.diagnostics ?? [])]
    .map(({ code, severity, message }) => ({ code, severity, message: retained(message).slice(0, 300) }));
  return trace("observation", { label, error, runs, issueRuns, diagnostics, stateFiles: stateFiles() });
};
const hooks = () => records.filter((record) => record.kind === "hook");
const commands = () => records.filter((record) => record.kind === "command");
const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (predicate()) return; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};
const hookOf = (session, event, since = 0) => hooks().slice(since).find((record) => record.payload.session_id === session && record.event === event && !record.payload.agent_id);
const stopsOf = (session) => hooks().filter((record) => record.payload.session_id === session && record.event === "Stop").length;

// A headless client: one `claude -p` process taking its user turns as
// stream-json on stdin, so the runner can observe between turns and end the
// session by closing its input, or kill it.
const client = async (name, cwd, { executable = launcher, leading = [], resumes = null } = {}) => {
  const child = spawn(executable, [...leading, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", ...commonArgs],
    { cwd, env, stdio: ["pipe", "pipe", "pipe"] });
  const state = { name, child, session: resumes, exited: null };
  let buffer = "";
  child.stdout.on("data", (chunk) => {
    buffer += chunk;
    let at;
    while ((at = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, at);
      buffer = buffer.slice(at + 1);
      try { const message = JSON.parse(line); if (message.session_id && !state.session) state.session = message.session_id; } catch {}
    }
  });
  child.stderr.on("data", () => {});
  child.on("exit", (status, signal) => { state.exited = { status, signal }; trace("client.exit", { name, status, signal }); });
  trace("client.spawn", { name, cwd, pid: child.pid });
  state.turn = async (label) => {
    const before = state.session ? stopsOf(state.session) : 0;
    child.stdin.write(JSON.stringify({ type: "user", message: { role: "user", content: [{ type: "text", text: `SPIKE:${label}` }] } }) + "\n");
    await waitFor(() => state.session && stopsOf(state.session) > before, `${name} ${label} Stop`, 90000);
    trace("turn", { client: name, label, session: state.session });
  };
  return state;
};
// A supervised background session: dispatched with `--bg`, found by name in the listing
// once its first turn has stopped.
const background = async (name, label, cwd) => {
  const dispatched = await claude(["--bg", `SPIKE:${label}`, "--name", name, ...commonArgs], { cwd });
  assert.equal(dispatched.status, 0, `dispatch ${name}: ${dispatched.stderr}`);
  let job;
  const end = Date.now() + 90000;
  while (Date.now() < end) {
    job = (await agentsJSON(`${name}-dispatched`)).find((entry) => entry.name === name && entry.sessionId);
    if (job && stopsOf(job.sessionId) > 0) break;
    await delay(1000);
  }
  assert(job && stopsOf(job.sessionId) > 0, `${name} stopped its first turn`);
  trace("background-session", { name, label, ...job });
  return job;
};

// A turn typed into a running background session through `claude attach` on a
// pseudo-terminal; closing the terminal detaches without stopping it.
const stripAnsi = (text) => text.replace(/\u001b\[[0-9;?]*[ -\/]*[@-~]/g, "").replace(/\u001b\][^\u0007]*\u0007/g, "");
const attachTurn = async (job, label) => {
  const before = stopsOf(job.sessionId);
  const child = spawn("script", ["-qfec", `${launcher} attach ${job.id}`, "/dev/null"],
    { cwd: fixture, env: { ...env, TERM: "xterm-256color", COLUMNS: "120", LINES: "40" }, stdio: ["pipe", "pipe", "pipe"] });
  let output = "";
  child.stdout.on("data", (chunk) => { output += stripAnsi(String(chunk)); });
  trace("attach", { job: job.id, label, pid: child.pid });
  try {
    await delay(4000);
    child.stdin.write(`SPIKE:${label}`);
    await delay(500);
    child.stdin.write("\r");
    await waitFor(() => stopsOf(job.sessionId) > before, `${job.name} attached ${label} Stop`, 90000);
  } catch (error) {
    if (process.env.SPIKE_DEBUG_TERMINAL === "1") writeFileSync(path.join(root, `attach-${label}.txt`), output);
    throw error;
  } finally {
    child.kill("SIGTERM");
    await delay(1000);
  }
  trace("turn", { background: job.name, label, session: job.sessionId });
};

// A terminal running Claude Code on a pseudo-terminal, typed into as a person
// would: a client of its own, or an attachment to a background session.
const terminal = (command, label) => {
  const child = spawn("script", ["-qfec", command, "/dev/null"],
    { cwd: fixture, env: { ...env, TERM: "xterm-256color", COLUMNS: "120", LINES: "40" }, stdio: ["pipe", "pipe", "pipe"] });
  let output = "";
  let exited = null;
  child.stdout.on("data", (chunk) => { output += stripAnsi(String(chunk)); });
  child.on("exit", (status, signal) => { exited = { status, signal }; trace("terminal.exit", { label, status, signal }); });
  trace("terminal", { label, command, pid: child.pid });
  return { child, exited: () => exited, shows: (text) => output.includes(text), dump: () => { if (process.env.SPIKE_DEBUG_TERMINAL === "1") writeFileSync(path.join(root, `terminal-${label}.txt`), output); },
    type: async (text) => { child.stdin.write(text); await delay(700); child.stdin.write("\r"); await delay(300); } };
};
// Longer than the settler of a background session's `SessionEnd` waits before it ends the
// run (`RETURN_SECONDS` in `deferred_end.py`).
const settlerWindow = 32000;
// What observation says of one Issue's runs over time, read without blocking
// the runner's own servers.
const issueRuns = (issueId) => new Promise((resolve) => {
  execFile(dashpot, ["--json"], { cwd: fixture, env, encoding: "utf8", timeout: 60000, maxBuffer: 1 << 26 }, (error, stdout) => {
    // A throw in this callback would end the runner before its cleanup.
    try {
      if (error) throw error;
      resolve({ runs: (JSON.parse(stdout).agentRuns ?? []).filter((run) => run.issueId === issueId)
        .map(({ processOrSession, state, observationTarget, orphaned, workers }) => ({ processOrSession, state, observationTarget, orphaned,
          workers: workers.map(({ workerId, issueId: assigned, state: working, listed }) => ({ workerId, issueId: assigned, state: working, listed })) })) });
    } catch (failure) { resolve({ error: String(failure).slice(0, 300) }); }
  });
});
// What the Event Logs say each `SessionEnd` of a session did to its run: the
// hook's own outcome, then its settler's where it left the run to one. Each
// is in the log of the Worktree the session ended in.
const endOutcomes = (session) => [fixture, sibling].map((worktree) => path.join(worktree, ".dashpot", "state", "events"))
  .flatMap((events) => { try { return readdirSync(events).sort().map((file) => path.join(events, file)); } catch { return []; } })
  .flatMap((file) => readFileSync(file, "utf8").trim().split("\n").map((line) => JSON.parse(line)))
  .filter((event) => event["event.name"] === "hook.outcome" && event["dashpot.hook.event"] === "SessionEnd" && event["dashpot.agent_session.id"] === session)
  .map((event) => ({ change: event["dashpot.work_store.change"], process: event["service.instance.id"], time: event.time }));
// End one session by `act`, then follow its hooks and its Issue's runs for
// `watch` ms after the end, or after its last return when it comes back.
const followEnd = async (name, session, act, { watch = 45000 } = {}) => {
  const issueId = `I_fixture_${endsNames.indexOf(name) + 1}`;
  const since = hooks().length;
  const at = Date.now();
  await act();
  const own = () => hooks().slice(since).filter((record) => record.payload.session_id === session && !record.payload.agent_id);
  const timeline = [];
  while (Date.now() - Math.max(at, own().findLast((record) => record.event === "SessionStart")?.receiptTime ?? 0) < watch) {
    const seen = Date.now() - at;
    timeline.push({ ms: seen, ...await issueRuns(issueId) });
    await delay(1000);
  }
  return trace("end.followed", { name, session, issueId, actedAt: at, watch, endOutcomes: endOutcomes(session),
    hooks: own().map((record) => ({ event: record.event, detail: record.payload.reason ?? record.payload.source ?? null, cwd: record.payload.cwd, pid: Number(record.env.CLAUDE_PID), ms: record.receiptTime - at })), timeline });
};
const hostPid = (job) => Number(hooks().findLast((record) => record.payload.session_id === job.sessionId && record.env?.CLAUDE_PID).env.CLAUDE_PID);
const signalSession = (name, job, signal) => {
  const pid = hostPid(job);
  assert(fixtureProcesses().some((entry) => entry.pid === pid), `${name} is a fixture process`);
  process.kill(pid, signal);
  trace("action.kill", { background: name, pid, signal });
};

try {
  trace("environment", { version, platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version,
    binary, executable: execFileSync("readlink", ["-f", binary], { encoding: "utf8" }).trim(), subscriptions: integration,
    flags: Object.fromEntries(Object.entries(env).filter(([key]) => key.startsWith("CLAUDE") || key.startsWith("DISABLE") || key === "ANTHROPIC_BASE_URL")),
    fixture, sibling, nested, disposable, idleMinutes, sessionEnds, backgroundLeadMinutes, attachClients, languageServer,
    dashpotHead: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    sourceSHA256: Object.fromEntries([...["run.mjs", "hook.mjs", "command.mjs", "ancestry.mjs", "language-server.mjs", "verify.mjs"].map((file) => [file, path.join(here, file)]),
      ...["harnesses.py", "hook_publish.py", "deferred_end.py", "work_reconciliation.py", "hook_records.py", "work.py"].map((file) => [`src/dashpot/sessions/${file}`, path.join(checkout, "src", "dashpot", "sessions", file)]),
      ["src/dashpot/hook.py", path.join(checkout, "src", "dashpot", "hook.py")]]
      .map(([name, file]) => [name, createHash("sha256").update(readFileSync(file)).digest("hex")])) });

  // The acceptance scenarios, unless the run is one of the others.
  if (idleMinutes === 0 && !sessionEnds && backgroundLeadMinutes === 0 && !attachClients && !languageServer) {
    // Scenario 1: a headless client moved by the worktree tools. Unbound, it
    // carries nothing; bound, EnterWorktree and ExitWorktree(keep) carry its
    // run; a background sub-agent outlives the parent's turn; closing the
    // client ends the run.
    trace("scenario", { name: "client-worktree-tools" });
    const c1 = await client("c1", fixture);
    await c1.turn("unbound-move");
    observe("c1-unbound-moved");
    await c1.turn("bind-1");
    observe("c1-bound");
    await c1.turn("enter-sibling");
    observe("c1-entered-sibling");
    await c1.turn("exit-keep");
    observe("c1-returned");
    await c1.turn("delegate-bg");
    observe("c1-parent-settled-child-working");
    await waitFor(() => commands().some((record) => record.label === "child-hold" && record.phase === "end"), "child hold ended", 60000);
    await waitFor(() => hooks().some((record) => record.event === "SubagentStop" && record.payload.session_id === c1.session), "c1 SubagentStop", 60000);
    await delay(1000);
    observe("c1-child-finished");
    c1.child.stdin.end();
    await waitFor(() => c1.exited && hookOf(c1.session, "SessionEnd"), "c1 SessionEnd and exit", 60000);
    observe("c1-ended");

    // Scenario 2: a persistent shell `cd` into the nested Worktree places the
    // session there but never carries its run; `work start` there switches
    // it. The client then dies without SessionEnd.
    trace("scenario", { name: "client-shell-cd" });
    const c2 = await client("c2", fixture);
    await c2.turn("bind-2-cd");
    observe("c2-shell-in-nested");
    await c2.turn("rebind-2");
    observe("c2-rebound-in-nested");
    c2.child.kill("SIGKILL");
    trace("action.kill", { client: "c2", pid: c2.child.pid, signal: "SIGKILL" });
    await waitFor(() => c2.exited, "c2 exit", 30000);
    await delay(1000);
    observe("c2-killed");

    // Scenario 2b: after the same persistent `cd`, EnterWorktree to the
    // Worktree the shell already reached is refused, so it cannot carry the
    // run there.
    trace("scenario", { name: "client-cd-then-enter" });
    const c4 = await client("c4", fixture);
    await c4.turn("bind-7-cd");
    observe("c4-shell-in-nested");
    await c4.turn("enter-nested");
    observe("c4-entered-nested");
    c4.child.stdin.end();
    await waitFor(() => c4.exited && hookOf(c4.session, "SessionEnd"), "c4 SessionEnd and exit", 60000);
    observe("c4-ended");

    // Scenario 3: ExitWorktree(remove) leaving a Worktree EnterWorktree created.
    trace("scenario", { name: "client-managed-remove" });
    const c3 = await client("c3", fixture);
    await c3.turn("managed-remove");
    observe("c3-removed");
    await c3.turn("path-remove");
    trace("disposable", { exists: (() => { try { return statSync(disposable).isDirectory(); } catch { return false; } })() });
    observe("c3-path-remove");
    c3.child.stdin.end();
    await waitFor(() => c3.exited && hookOf(c3.session, "SessionEnd"), "c3 SessionEnd and exit", 60000);
    observe("c3-ended");

    // Scenario 4: two background sessions under one supervisor. The first
    // binds and enters the sibling Worktree, then dies abruptly and is
    // replaced; the second stays bound in the main Worktree throughout.
    trace("scenario", { name: "background-sessions" });
    const w1 = await background("fixture-w1", "background-carry", fixture);
    const w2 = await background("fixture-w2", "background-bound", fixture);
    observe("two-sessions-bound");
    const beforeKill = hooks().length;
    assert(fixtureProcesses().some((entry) => entry.pid === w1.pid), "w1 is a fixture process");
    process.kill(w1.pid, "SIGKILL");
    trace("action.kill", { background: "w1", pid: w1.pid, signal: "SIGKILL" });
    await waitFor(() => hookOf(w1.sessionId, "SessionStart", beforeKill), "w1 replacement SessionStart", 90000);
    const replacement = Number(hookOf(w1.sessionId, "SessionStart", beforeKill).env.CLAUDE_PID);
    const probeReplacement = (label) => { try { trace("replacement", { label, ...describe(replacement) }); } catch { trace("replacement", { label, pid: replacement, gone: true }); } };
    probeReplacement("started");
    await delay(2000);
    probeReplacement("settled");
    await agentsJSON("w1-replaced");
    observe("w1-replaced");
    // The replacement's next turn, typed into the attached session as a person would.
    await attachTurn(w1, "after-replace");
    probeReplacement("after-turn");
    observe("w1-replaced-turn");

    // Scenario 5: the supervisor is replaced while its sessions keep running.
    trace("scenario", { name: "supervisor-replacement" });
    await claude(["daemon", "stop", "--any", "--keep-workers"], { timeout: 30000 });
    await delay(2000);
    trace("processes", { label: "supervisor-stopped", processes: fixtureProcesses().map(({ pid, ppid, comm, cmdline }) => ({ pid, ppid, comm, cmdline })) });
    observe("supervisor-stopped");
    await background("fixture-w3", "background-plain", sibling);
    await delay(2000);
    await agentsJSON("supervisor-replaced");
    trace("processes", { label: "supervisor-replaced", processes: fixtureProcesses().map(({ pid, ppid, comm, cmdline }) => ({ pid, ppid, comm, cmdline })) });
    observe("supervisor-replaced");

    // Scenario 6: an explicit stop of a bound session, then its respawn.
    trace("scenario", { name: "stop-respawn" });
    let before = hooks().length;
    await claude(["stop", w2.id], { timeout: 30000 });
    await delay(3000);
    observe("w2-stopping");
    await delay(settlerWindow);
    trace("background-session.stop", { background: "w2", hooks: hooks().slice(before).map((record) => [record.event, record.payload.session_id === w2.sessionId, record.payload.reason ?? record.payload.source ?? null]) });
    observe("w2-stopped");
    before = hooks().length;
    await claude(["respawn", w2.id], { timeout: 30000 });
    await waitFor(() => hookOf(w2.sessionId, "SessionStart", before), "w2 respawn SessionStart", 90000);
    await delay(2000);
    observe("w2-respawned");
    // The replaced process dies again and is stopped before its replacement
    // runs any turn, so the only hook at its Worktree is its SessionEnd.
    trace("scenario", { name: "replacement-stopped-before-turn" });
    const current = Number(hooks().filter((record) => record.payload.session_id === w1.sessionId && record.env?.CLAUDE_PID).at(-1).env.CLAUDE_PID);
    before = hooks().length;
    process.kill(current, "SIGKILL");
    trace("action.kill", { background: "w1", pid: current, signal: "SIGKILL" });
    await waitFor(() => hookOf(w1.sessionId, "SessionStart", before), "w1 second replacement SessionStart", 90000);
    await delay(2000);
    observe("w1-replaced-again");
    before = hooks().length;
    await claude(["stop", w1.id], { timeout: 30000 });
    await delay(3000);
    observe("w1-stopping");
    await delay(settlerWindow);
    trace("background-session.stop", { background: "w1", hooks: hooks().slice(before).map((record) => [record.event, record.payload.session_id === w1.sessionId, record.payload.reason ?? record.payload.source ?? null]) });
    observe("w1-stopped");

    // Scenario 8: a bound session's process dies while no supervisor runs, so nothing
    // replaces it until `claude respawn` brings it back.
    trace("scenario", { name: "respawn-after-abrupt-exit" });
    const w5 = await background("fixture-w5", "background-respawn", fixture);
    observe("w5-bound");
    await claude(["daemon", "stop", "--any", "--keep-workers"], { timeout: 30000 });
    await delay(2000);
    before = hooks().length;
    assert(fixtureProcesses().some((entry) => entry.pid === w5.pid), "w5 is a fixture process");
    process.kill(w5.pid, "SIGKILL");
    trace("action.kill", { background: "w5", pid: w5.pid, signal: "SIGKILL" });
    await delay(15000);
    trace("background-session.unsupervised-kill", { hooks: hooks().slice(before).filter((record) => record.payload.session_id === w5.sessionId).map((record) => [record.event, record.payload.source ?? record.payload.reason ?? null]) });
    await agentsJSON("w5-killed", true);
    observe("w5-killed");
    before = hooks().length;
    await claude(["respawn", w5.id], { timeout: 30000 });
    await waitFor(() => hookOf(w5.sessionId, "SessionStart", before), "w5 respawn SessionStart", 90000);
    const respawned = Number(hookOf(w5.sessionId, "SessionStart", before).env.CLAUDE_PID);
    try { trace("respawned", { label: "started", ...describe(respawned) }); } catch { trace("respawned", { label: "started", pid: respawned, gone: true }); }
    await delay(2000);
    await agentsJSON("w5-respawned");
    observe("w5-respawned");
    await attachTurn(w5, "after-respawn");
    observe("w5-respawned-turn");
  }

  // The session-ends run (#530): one bound background session per way of ending, and the
  // clients that are none, each ended and then followed.
  if (sessionEnds) {
    const bound = {};
    for (const name of endsSessions) bound[name] = await background(`fixture-${name}`, `${name}-bind`, fixture);
    observe("sessions-bound");

    trace("scenario", { name: "one-end-each" });
    const before = stopsOf(bound.busy.sessionId);
    const busyTurn = attachTurn(bound.busy, "ends-busy").catch((error) => trace("turn.cut", { background: "busy", stops: stopsOf(bound.busy.sessionId) - before, error: String(error).slice(0, 200) }));
    await waitFor(() => commands().some((record) => record.label === "ends-busy" && record.phase === "start"), "busy turn began", 60000);
    await Promise.all([
      followEnd("term", bound.term.sessionId, () => signalSession("term", bound.term, "SIGTERM")),
      followEnd("busy", bound.busy.sessionId, () => signalSession("busy", bound.busy, "SIGTERM")),
      followEnd("kill", bound.kill.sessionId, () => signalSession("kill", bound.kill, "SIGKILL")),
      followEnd("abort", bound.abort.sessionId, () => signalSession("abort", bound.abort, "SIGABRT")),
      followEnd("segv", bound.segv.sessionId, () => signalSession("segv", bound.segv, "SIGSEGV")),
      followEnd("ptyhost", bound.ptyhost.sessionId, () => {
        const parent = describe(hostPid(bound.ptyhost)).ppid;
        assert(describe(parent).cmdline.startsWith("claude bg-pty-host "), "the session's parent process is its PTY host");
        process.kill(parent, "SIGKILL");
        trace("action.kill", { background: "ptyhost", target: "its PTY host", pid: parent, signal: "SIGKILL" });
      }),
      followEnd("stop", bound.stop.sessionId, () => claude(["stop", bound.stop.id], { timeout: 30000 })),
      followEnd("moved", bound.moved.sessionId, () => signalSession("moved", bound.moved, "SIGTERM")),
      followEnd("returned", bound.returned.sessionId, async () => { await claude(["stop", bound.returned.id], { timeout: 30000 }); await delay(3000); await claude(["respawn", bound.returned.id], { timeout: 30000 }); }),
    ]);
    await busyTurn;
    await agentsJSON("one-end-each", true);
    for (const name of ["term", "busy", "kill", "abort", "segv", "ptyhost", "moved", "returned"]) {
      await attachTurn(bound[name], `${name}-after`).catch((error) => trace("turn.failed", { background: name, error: String(error).slice(0, 200) }));
    }
    observe("one-end-each-after");

    // One session signalled each time it comes back: `spaced` once it has run
    // for a while, `quick` as soon as it is up, to see whether the supervisor
    // backs off or gives up.
    trace("scenario", { name: "repeated-ends" });
    const repeat = async (name, rounds, rest) => {
      for (let round = 1; round <= rounds; round++) {
        const start = hooks().length;
        const at = Date.now();
        signalSession(name, bound[name], "SIGTERM");
        const came = await waitFor(() => hookOf(bound[name].sessionId, "SessionStart", start), `${name} round ${round}`, 90000).then(() => true, () => false);
        await delay(500);
        trace("repeated.round", { name, round, came, hooks: hooks().slice(start).filter((record) => record.payload.session_id === bound[name].sessionId)
          .map((record) => ({ event: record.event, detail: record.payload.reason ?? record.payload.source ?? null, pid: Number(record.env.CLAUDE_PID), ms: record.receiptTime - at })),
        ...await issueRuns(`I_fixture_${endsNames.indexOf(name) + 1}`) });
        if (!came) return;
        await delay(rest);
      }
      await attachTurn(bound[name], `${name}-after`).catch((error) => trace("turn.failed", { background: name, error: String(error).slice(0, 200) }));
    };
    await Promise.all([repeat("spaced", 5, 9000), repeat("quick", 6, 500)]);
    await agentsJSON("repeated-ends", true);
    // Why the supervisor gives up on a session is only in its own log.
    trace("supervisor.settled", { lines: readFileSync(path.join(env.CLAUDE_CONFIG_DIR, "daemon.log"), "utf8").split("\n").filter((line) => line.includes(" bg settled ")) });

    // Ends with a client attached: a signal, and `/exit`, `/stop` and `/clear`
    // typed there.
    trace("scenario", { name: "attached-ends" });
    for (const [name, act] of [["attached", null], ["exit", "/exit"], ["typedstop", "/stop"], ["clear", "/clear"]]) {
      const attachment = terminal(`${launcher} attach ${bound[name].id}`, name);
      await delay(4000);
      await followEnd(name, bound[name].sessionId, () => act === null ? signalSession(name, bound[name], "SIGTERM") : attachment.type(act));
      trace("attachment", { name, exited: attachment.exited() });
      attachment.dump();
      attachment.child.kill("SIGTERM");
      await delay(1000);
    }
    await agentsJSON("attached-ends", true);

    // Sessions that are not in the background: the launcher's client and terminal, the
    // versioned executable a person ran themselves, and clients a background session's
    // own shell started.
    trace("scenario", { name: "client-ends" });
    await attachTurn(bound.kill, "ends-nested");
    const versionedId = randomUUID();
    for (const [name, options] of [["headless", {}], ["versioned", { executable: binary, leading: ["--session-id", versionedId] }],
      ["resumed", { executable: binary, leading: ["--resume", versionedId], resumes: versionedId }]]) {
      const own = await client(name, fixture, options);
      await own.turn(`${name}-bind`);
      await followEnd(name, own.session, () => own.child.stdin.end(), { watch: 6000 });
    }
    const typed = terminal(`${launcher} ${commonArgs.join(" ")}`, "terminal");
    await delay(5000);
    const typedSince = hooks().length;
    await typed.type("SPIKE:terminal-bind");
    typed.dump();
    await waitFor(() => hooks().slice(typedSince).some((record) => record.event === "Stop"), "terminal bound", 90000);
    const typedSession = hooks().slice(typedSince).find((record) => record.event === "Stop").payload.session_id;
    await followEnd("terminal", typedSession, () => typed.type("/exit"), { watch: 6000 });
    typed.dump();
    typed.child.kill("SIGTERM");

    // A session signalled with no supervisor to bring it back, and then every
    // session ended by the supervisor's own stop.
    trace("scenario", { name: "supervisor-ends" });
    await claude(["daemon", "stop", "--any", "--keep-workers"], { timeout: 30000 });
    await delay(2000);
    await followEnd("unsupervised", bound.unsupervised.sessionId, () => signalSession("unsupervised", bound.unsupervised, "SIGTERM"));
    await background("fixture-revive", "background-plain", sibling);
    await followEnd("daemon", bound.daemon.sessionId, () => claude(["daemon", "stop", "--any"], { timeout: 30000 }));
    observe("all-ended");
  }

  // The idle-eviction run: a bound session left idle until the supervisor
  // retires it, then attached again.
  if (idleMinutes > 0) {
    trace("scenario", { name: "idle-eviction", minutes: idleMinutes });
    const w4 = await background("fixture-w4", "background-idle", fixture);
    observe("w4-bound");
    const deadline = Date.now() + idleMinutes * 60000;
    let alive = true;
    while (alive && Date.now() < deadline) {
      await delay(60000);
      alive = fixtureProcesses().some((entry) => entry.pid === w4.pid);
      let state = null;
      try { state = JSON.parse(readFileSync(path.join(env.CLAUDE_CONFIG_DIR, "jobs", w4.id, "state.json"), "utf8")); } catch {}
      trace("idle.poll", { alive, state: state && { state: state.state, tempo: state.tempo, inFlight: state.inFlight, updatedAt: state.updatedAt } });
    }
    await delay(3000);
    trace("idle.outcome", { retired: !alive, hooks: hooks().filter((record) => record.payload.session_id === w4.sessionId).map((record) => [record.event, record.payload.reason ?? record.payload.source ?? null, record.receiptTime]) });
    await agentsJSON("w4-idle", true);
    observe("w4-idle");
    if (!alive) {
      await attachTurn(w4, "after-idle");
      await agentsJSON("w4-attached", true);
      observe("w4-attached");
    }
  }

  // The background-Lead run (#937).
  if (backgroundLeadMinutes > 0) {
    // The time since boot counts a suspended machine and the monotonic clock
    // does not, so the two part by as long as the laptop slept.
    const clocks = () => ({ uptimeMs: Math.round(Number(readFileSync("/proc/uptime", "utf8").split(" ")[0]) * 1000), monotonicMs: Number(process.hrtime.bigint() / 1000000n) });
    const processOf = (pid) => { try { const { startTime, comm } = describe(pid); return { pid, startTime, comm }; } catch { return null; } };
    const jobState = (job) => {
      try {
        const { state, tempo, inFlight, updatedAt } = JSON.parse(readFileSync(path.join(env.CLAUDE_CONFIG_DIR, "jobs", job.id, "state.json"), "utf8"));
        return { state, tempo, inFlight, updatedAt };
      } catch { return null; }
    };
    // A Lead is ready once it has assigned its sub-agent; without that the long
    // run would show nothing of a Worker.
    const lead = async (name) => {
      const job = await background(`fixture-lead-${name}`, `lead-${name}`, fixture);
      const assigned = commands().find((record) => record.label === `lead-${name}-assign` && record.phase === "end");
      assert.equal(assigned?.dashpot?.status, 0, `${name}: ${assigned?.dashpot?.stderr}`);
      return job;
    };
    const childCommands = (name) => commands().filter((record) => record.label.startsWith(`lead-${name}-child-`));
    const sessionHooks = (job, since = 0) => hooks().slice(since).filter((record) => record.payload.session_id === job.sessionId)
      .map((record) => ({ event: record.event, detail: record.payload.reason ?? record.payload.source ?? null, agentId: record.payload.agent_id ?? null, pid: Number(record.env.CLAUDE_PID), at: record.receiptTime }));
    trace("clocks", { label: "start", ...clocks() });

    // The process that runs the session, and so its sub-agent, is signalled
    // while the sub-agent's command runs. Its supervisor lives.
    trace("scenario", { name: "lead-process-ends" });
    const signalled = async (name, signal) => {
      const job = await lead(name);
      await waitFor(() => childCommands(name).filter((record) => record.phase === "start").length > 1, `${name} sub-agent works`, 60000);
      await delay(3000);
      const command = childCommands(name).at(-1);
      assert.equal(command.phase, "start", `${name}: a sub-agent's command is running`);
      const issueId = `I_fixture_${leads[name].issue}`;
      const shell = processOf(command.pid);
      trace("lead.before", { name, session: job.sessionId, command: command.label, shell, ...await issueRuns(issueId) });
      const since = hooks().length;
      const at = Date.now();
      signalSession(`lead-${name}`, job, signal);
      const timeline = [];
      while (Date.now() - at < 270000) {
        const ms = Date.now() - at;
        const now = processOf(command.pid);
        timeline.push({ ms, commandAlive: now !== null && now.startTime === shell.startTime, ...await issueRuns(issueId) });
        await delay(ms < 30000 ? 1000 : 5000);
      }
      trace("lead.signalled", { name, session: job.sessionId, signal, pid: job.pid, actedAt: at, hooks: sessionHooks(job, since), timeline });
      await attachTurn(job, `lead-${name}-after`);
      trace("lead.after", { name, session: job.sessionId, ...await issueRuns(issueId) });
      await claude(["stop", job.id], { timeout: 30000 });
    };
    // Both are over before a failure of either reaches the cleanup.
    const failed = (await Promise.allSettled([signalled("killed", "SIGKILL"), signalled("terminated", "SIGTERM")])).find((result) => result.status === "rejected");
    if (failed) throw failed.reason;

    // Two Leads whose turn has ended while their sub-agent has work, and beside
    // them a bound session with nothing to do, which shows when this supervisor
    // retires an idle one. No client is attached to any of them, and
    // `claude agents` is not run until the end.
    trace("scenario", { name: "lead-outlives-turn", minutes: backgroundLeadMinutes });
    const watched = {
      many: await lead("many"),
      one: await lead("one"),
      idle: await background("fixture-w4", "background-idle", fixture),
    };
    const processes = Object.fromEntries(Object.entries(watched).map(([name, job]) => [name, processOf(job.pid)]));
    trace("lead.watched", { processes, sessions: Object.fromEntries(Object.entries(watched).map(([name, job]) => [name, job.sessionId])) });
    observe("leads-settled");
    // Over once the sub-agent's last command has ended, the sub-agent has
    // stopped after it, and the Lead has ended a later turn.
    const finished = (name) => {
      const end = childCommands(name).filter((record) => record.phase === "end")[leads[name].holds.length - 1];
      const own = hooks().filter((record) => record.payload.session_id === watched[name].sessionId && record.receipt > end?.receipt);
      const stop = own.findIndex((record) => record.event === "SubagentStop");
      return stop >= 0 && own.slice(stop).some((record) => record.event === "Stop");
    };
    const deadline = Date.now() + (backgroundLeadMinutes + 15) * 60000;
    let sessions;
    for (let last = false; !last;) {
      last = Date.now() > deadline || (finished("many") && finished("one"));
      sessions = {};
      for (const [name, job] of Object.entries(watched)) {
        const now = processOf(job.pid);
        const command = name === "idle" ? undefined : childCommands(name).findLast((record) => record.phase === "start");
        sessions[name] = { alive: now !== null && now.startTime === processes[name].startTime, job: jobState(job),
          command: command?.label,
          ...await issueRuns(`I_fixture_${name === "idle" ? 5 : leads[name].issue}`) };
      }
      trace("lead.poll", { ...clocks(), sessions });
      if (!last) await delay(30000);
    }
    await delay(3000);
    trace("lead.outcome", { sessions: Object.fromEntries(Object.entries(watched).map(([name, job]) => [name, { pid: job.pid, hooks: sessionHooks(job) }])) });
    trace("supervisor.log", { lines: readFileSync(path.join(env.CLAUDE_CONFIG_DIR, "daemon.log"), "utf8").split("\n").filter((line) => line.includes(" [bg] ")) });
    observe("leads-finished");
    await agentsJSON("leads-finished", true);
    // A Lead that was retired is attached again, as a person would.
    for (const name of ["many", "one"]) {
      if (sessions[name].alive) continue;
      await attachTurn(watched[name], `lead-${name}-after`);
      trace("lead.after", { name, session: watched[name].sessionId, ...await issueRuns(`I_fixture_${leads[name].issue}`) });
    }
    trace("clocks", { label: "end", ...clocks() });
  }

  // The attach-clients run (#702): one bound background session and the
  // clients attached to it, looked at after each step.
  if (attachClients) {
    trace("scenario", { name: "attach-clients" });
    const shared = await background("fixture-shared", "shared-bind", fixture);
    const clients = {};
    const turns = [];
    // A client is the process `claude attach` runs as below its terminal. It
    // stops being one when it ends, or goes on as something else. Once found it
    // is looked up by its pid, since one that outlived its terminal would no
    // longer descend from it.
    const clientProcess = ({ pid: known, terminal: { child } }) => fixtureProcesses().find((entry) => (known ? entry.pid === known
      : entry.pid !== child.pid && ancestry(entry.pid, 6, child.pid).some(({ pid }) => pid === child.pid))) ?? null;
    const isAttached = (client) => clientProcess(client)?.cmdline.startsWith(`${launcher} attach `) ?? false;
    const look = async (label) => {
      await agentsJSON(label, true);
      observe(label);
      trace("clients", { label, clients: Object.fromEntries(Object.entries(clients).map(([name, client]) => [name,
        { pid: client.pid, process: clientProcess(client), exited: client.terminal.exited(), shows: turns.filter((turn) => client.terminal.shows(answerOf(turn))) }])) });
    };
    const attach = async (name) => {
      clients[name] = { terminal: terminal(`${launcher} attach ${shared.id}`, `client-${name}`) };
      await waitFor(() => isAttached(clients[name]), `client ${name} started`, 15000);
      clients[name].pid = clientProcess(clients[name]).pid;
      await delay(4000);
      await look(`${name}-attached`);
    };
    const type = async (name, turn) => {
      turns.push(turn);
      trace("typed", { client: name, turn });
      await clients[name].terminal.type(`SPIKE:${turn}`);
    };
    const turnFrom = async (name, turn) => {
      const before = stopsOf(shared.sessionId);
      await type(name, turn);
      await waitFor(() => stopsOf(shared.sessionId) > before, `${turn} Stop`, 60000);
      await delay(2000);
      await look(turn);
    };
    // `/exit` leaves the `claude agents` view in the terminal, which goes with
    // the terminal.
    const leave = async (name) => {
      trace("typed", { client: name, turn: "/exit" });
      await clients[name].terminal.type("/exit");
      await waitFor(() => !isAttached(clients[name]), `client ${name} left`, 30000);
      await delay(4000);
      await look(`${name}-left`);
      clients[name].terminal.child.kill("SIGTERM");
      await waitFor(() => !clientProcess(clients[name]) && clients[name].terminal.exited(), `client ${name}'s terminal closed`, 30000);
      await delay(2000);
      await look(`${name}-closed`);
    };
    await look("alone");
    // The control: what `/exit` does in the only client the session has had.
    await attach("only");
    await leave("only");
    await attach("a");
    await attach("b");
    await turnFrom("a", "shared-from-a");
    await turnFrom("b", "shared-from-b");
    // A prompt from one client while the other's turn runs.
    await type("a", "shared-long");
    await waitFor(() => commands().some((record) => record.label === "shared-long" && record.phase === "start"), "long turn began", 60000);
    await delay(2000);
    await type("b", "shared-queued");
    await waitFor(() => {
      const shown = commands().find((record) => record.label === "shared-show-queued" && record.phase === "end");
      return shown && hooks().some((record) => record.event === "Stop" && record.receipt > shown.receipt);
    }, "queued turn Stop", 90000);
    await delay(2000);
    await look("shared-queued");
    await leave("a");
    await turnFrom("b", "shared-b-alone");
    process.kill(clients.b.terminal.child.pid, "SIGKILL");
    trace("action.kill", { client: "b", target: "its terminal", pid: clients.b.terminal.child.pid, signal: "SIGKILL" });
    await waitFor(() => !clientProcess(clients.b) && clients.b.terminal.exited(), "client b gone", 30000);
    await delay(2000);
    await look("b-gone");
    await attach("c");
    await turnFrom("c", "shared-from-c");
    await claude(["stop", shared.id], { timeout: 30000 });
    await delay(3000);
    await look("stopping");
    await delay(settlerWindow);
    await look("stopped");
    for (const client of Object.values(clients)) { client.terminal.dump(); client.terminal.child.kill("SIGTERM"); }
  }

  // The language-server run (#697): a terminal session enters the sibling
  // Worktree, edits there, leaves it and edits in the main one, and then ends:
  // the first by `/exit`, the second with its terminal.
  if (languageServer) {
    const serverEvents = () => { try { return readFileSync(serverLog, "utf8").trim().split("\n").map((line) => JSON.parse(line)); } catch { return []; } };
    const servers = () => fixtureProcesses().filter((entry) => entry.cmdline.includes("language-server.mjs")).map(({ pid, ppid, startTime, cwd }) => ({ pid, ppid, startTime, cwd }));
    const look = (session, label, fields = {}) => {
      const running = servers();
      const checked = spawnSync(dashpot, ["worktree", "check", "--json", sibling], { cwd: fixture, env, encoding: "utf8", timeout: 60000 });
      let removal = null;
      try { const { removable, obstacles } = JSON.parse(checked.stdout); removal = { removable, obstacles: obstacles.map(({ kind, detail }) => ({ kind, detail })) }; } catch {}
      return trace("language-servers", { session, label, ...fields, servers: running, removal, status: checked.status, stderr: checked.stderr.slice(-500) });
    };
    for (const name of serverSessions) {
      trace("scenario", { name: `language-server-${name}` });
      const since = hooks().length;
      const typed = terminal(`${launcher} --plugin-dir ${plugin} ${commonArgs.join(" ")}`, name);
      await delay(5000);
      const own = () => hooks().slice(since);
      for (const step of ["enter", "write", "leave", "main"]) {
        const before = own().filter((record) => record.event === "Stop").length;
        await typed.type(`SPIKE:server-${name}-${step}`);
        await waitFor(() => own().filter((record) => record.event === "Stop").length > before, `${name} ${step} Stop`, 60000);
        await delay(2000);
        look(name, step);
      }
      const { payload: { session_id: session }, env: { CLAUDE_PID: host } } = own().findLast((record) => record.event === "Stop");
      const alive = (pid) => fixtureProcesses().some((entry) => entry.pid === Number(pid));
      trace("language-server.ending", { name, session, host: Number(host), by: name === "exited" ? "/exit" : "SIGKILL of its terminal" });
      const at = Date.now();
      if (name === "exited") await typed.type("/exit"); else process.kill(typed.child.pid, "SIGKILL");
      await waitFor(() => !alive(host), `${name} session ended`, 30000);
      const gone = Date.now();
      await delay(1000);
      look(name, "after-1s", { endedMs: gone - at, sinceEndMs: Date.now() - gone });
      await delay(Math.max(0, gone + 5000 - Date.now()));
      look(name, "after-5s", { endedMs: gone - at, sinceEndMs: Date.now() - gone });
      typed.dump();
      typed.child.kill("SIGTERM");
      trace("language-server.log", { name, events: serverEvents() });
    }
  }
  console.log(`All scenarios completed: ${root}`);
} finally {
  // Leave nothing of the isolated clients and supervisor behind.
  await claude(["daemon", "stop", "--any"], { timeout: 30000 }).catch(() => {});
  await delay(1000);
  for (const entry of fixtureProcesses()) {
    trace("cleanup.kill", { pid: entry.pid, cmdline: entry.cmdline });
    try { process.kill(entry.pid, "SIGKILL"); } catch {}
  }
  await delay(500);
  trace("cleanup.remaining", { pids: fixtureProcesses().map((entry) => entry.pid) });
  sink.server.closeAllConnections(); sink.server.close(); model.server.closeAllConnections(); model.server.close();
  trace("artifact", { root });
  console.log(`Metadata trace: ${tracePath}`);
  if (process.env.SPIKE_REMOVE_FIXTURE === "1") rmSync(root, { recursive: true });
}
