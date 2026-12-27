// Isolated Claude Code experiment for Issue #279, re-pinned for #474: which
// Worktree a sub-agent works in and which agent started it, as far as its
// hooks, its shell, Claude Code's own metadata file and its transcript say.
// Drives a pinned Claude Code binary against a loopback Messages API fixture
// with an isolated configuration directory, headless, on a pseudo-terminal and
// with `--bg`, and records hook and shell evidence as a metadata-only trace.
// It asserts nothing about outcomes, which the independent verifier checks,
// except that a tool a scenario calls was offered: a missing one fails the run.
//
// Usage: TMPDIR=<private directory> setsid -f node run.mjs <absolute claude binary> [expected version]
// SPIKE_ONLY=<comma-separated scenario names> runs a subset.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, execFileSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "./ancestry.mjs";
import { metadata } from "./metadata.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const tmpParent = os.tmpdir();
assert(tmpParent !== "/tmp", "Set TMPDIR to a private directory: the trace scrubs its path");
// A harness process above the runner is one the fixture's hook records would
// be taken to belong to, so refuse to start below one.
const host = ancestry(process.ppid, 64, 1).find((entry) => /^(claude|codex|opencode)/.test(entry.comm) || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!host, `Run this outside every harness session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);
const root = mkdtempSync(path.join(tmpParent, "dashpot-claude-279-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const nested = path.join(fixture, "nested");
// A linked Worktree beside the Repository, where Dashpot creates Issue
// Worktrees, and two where Claude Code keeps the worktrees it manages.
const sibling = path.join(root, "repository.worktrees", "sibling");
const managed = path.join(fixture, ".claude", "worktrees", "managed");
const second = path.join(fixture, ".claude", "worktrees", "second");
const gates = path.join(root, "gates");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// The retained stream names the disposable fixture root, this directory and
// the operator's directories by placeholder: they say nothing of Claude Code.
// A transcript directory's name is the working directory's with every other
// character than a letter or digit replaced, so that form is scrubbed too.
const slug = (directory) => directory.replace(/[^A-Za-z0-9]/g, "-");
const scrubbed = [[root, "$ROOT"], [slug(root), "$ROOT-SLUG"], [tmpParent, "$TMPDIR"], [slug(tmpParent), "$TMPDIR-SLUG"],
  [here, "$EXPERIMENT"], [checkout, "$CHECKOUT"], [os.homedir(), "$HOME"], [slug(os.homedir()), "$HOME-SLUG"]];
const retained = (text) => scrubbed.reduce((kept, [value, name]) => kept.replaceAll(value, name), String(text));
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const binary = process.argv[2];
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Claude Code binary");
const expectedVersion = process.argv[3] ?? "2.1.358";
// The retained release is run read-only, through a launcher of the fixture's.
const launchers = path.join(root, "bin");
mkdirSync(launchers);
const launcher = path.join(launchers, "claude");
symlinkSync(binary, launcher);

const env = {
  PATH: `${launchers}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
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
  // The loopback fixture has no server-side auto-mode classifier; the fixture
  // model answers the local one.
  CLAUDE_CODE_AUTO_MODE_SERVER: "0",
  TERM: "dumb",
  // Ancestry walks from hooks and shells end at this runner.
  SPIKE_STOP_PID: String(process.pid),
  SPIKE_GATES: gates,
};
for (const dir of [fixture, nested, gates, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME,
  env.XDG_STATE_HOME, env.TMPDIR, env.CLAUDE_CONFIG_DIR]) mkdirSync(dir, { recursive: true });
const version = execFileSync(launcher, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
writeFileSync(path.join(nested, ".keep"), "");
writeFileSync(path.join(fixture, ".git", "info", "exclude"), "/.claude/\n");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");
git("worktree", "add", "-b", "sibling", sibling);
git("worktree", "add", "-b", "managed", managed);
git("worktree", "add", "-b", "second", second);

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
// The variables whose values name a session, a process or a fixture path.
// Every other variable is traced by name alone, and only a CLAUDE one is.
const identities = ["CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_PROJECT_DIR", "CLAUDE_CONFIG_DIR", "CLAUDE_JOB_DIR"];
// Whole environments stay in memory, for the comparisons a scenario asks for.
const environments = new Map();
const sink = await listen(async (req, res) => {
  const { env: full = {}, ancestry: chain = [], ...record } = await body(req);
  const who = record.kind === "command" ? `command ${record.label}` : `hook ${record.event} ${record.toolInput?.label ?? ""}`;
  environments.set(who, full);
  trace(new URL(req.url, "http://fixture").pathname.slice(1), { ...record,
    // A command line can carry the prompt, so an ancestor is its name alone.
    ancestry: chain.map(({ pid, ppid, comm }) => ({ pid, ppid, comm })),
    env: Object.fromEntries(identities.filter((name) => name in full).map((name) => [name, full[name]])),
    envNames: record.kind === "command" ? Object.keys(full).filter((name) => name.includes("CLAUDE")).sort() : undefined });
  if (record.kind === "command") writeFileSync(path.join(gates, `${record.label}.${record.phase}`), "");
  res.end("{}");
});
env.SPIKE_SINK = sink.url;
// Which variables tell one environment from another, over all of them, not
// the CLAUDE ones alone.
const compare = (one, other) => {
  const [a, b] = [environments.get(one), environments.get(other)];
  assert(a && b, `both environments were recorded: ${one}, ${other}`);
  trace("environment.compare", { one, other, onlyOne: Object.keys(a).filter((name) => !(name in b)).sort(), onlyOther: Object.keys(b).filter((name) => !(name in a)).sort(),
    differing: Object.keys(a).filter((name) => name in b && a[name] !== b[name]).sort(), shared: Object.keys(a).filter((name) => name in b).length });
};

// The fixture model: the latest `SPIKE:<label>` in the conversation selects a
// fixed tool sequence, and the turn ends once every step has a tool result.
const commandScript = path.join(here, "command.mjs");
const bash = (command, extra = {}) => ({ tool: "Bash", input: { command, description: "Report fixture identity", ...extra } });
const report = (label, hold = 200) => bash(`${process.execPath} ${commandScript} ${label} ${hold}`);
const until = (label, gate) => bash(`${process.execPath} ${commandScript} ${label} until ${gate}`);
const inDir = (directory, step) => bash(`cd ${directory} && ${step.input.command}`);
const delegate = (child, extra = { run_in_background: false }) => ({ tool: "Agent", input: { description: `Fixture ${child}`, prompt: `SPIKE:${child}`, subagent_type: "general-purpose", ...extra } });
const background = { run_in_background: true };
const enter = (directory) => ({ tool: "EnterWorktree", input: { path: directory } });
const send = (message, to = "$AGENT_ID") => ({ tool: "SendMessage", input: { to, summary: "Fixture message", message } });
const write = (name, directory = sibling) => ({ tool: "Write", input: { file_path: path.join(directory, name), content: "fixture\n" } });
const modes = ["print-auto", "interactive", "interactive-auto", "bg"];
const sequences = {
  // Parent stays at the launch directory; the child changes directory.
  "parent-root": () => [delegate("child-cd")],
  // Parent changes directory inside and outside the project before spawning.
  "parent-cd-nested": () => [bash(`cd ${nested}`), report("parent-nested"), delegate("child-report")],
  "parent-cd-sibling": () => [bash(`cd ${sibling}`), report("parent-sibling"), delegate("child-report")],
  // Parent moves with EnterWorktree, as Dashpot's Issue work does, then spawns.
  "parent-enter": () => [enter(sibling), report("parent-entered"), delegate("child-report")],
  // The sub-agent gets its own worktree from the Agent tool.
  "parent-isolated": () => [delegate("child-report", { isolation: "worktree", run_in_background: false })],
  // A sub-agent whose `cd` is a command of its own, inside and outside the project.
  "parent-child-cd-alone": () => [delegate("child-cd-alone")],
  // A background sub-agent that changes directory.
  "parent-bg": () => [delegate("child-cd-bg", background)],
  "child-report": () => [report("child")],
  "child-cd": () => [report("child-start"), inDir(sibling, report("child-after-cd")), report("child-next")],
  "child-cd-alone": () => [bash(`cd ${nested}`), report("child-after-cd-nested"), bash(`cd ${sibling}`), report("child-after-cd-sibling")],
  "child-cd-bg": () => [report("child-bg-start"), inDir(sibling, report("child-bg-after-cd")), report("child-bg-next")],
  // An Agent call that names a `cwd` the tool's schema does not offer.
  "parent-cwd": () => [delegate("child-report", { cwd: sibling, run_in_background: false })],
  // The sub-agent works on files in the sibling Worktree by absolute path.
  "parent-files": () => [delegate("child-files")],
  "child-files": () => [{ tool: "Read", input: { file_path: path.join(sibling, "nested", ".keep") } }, write("written.txt"),
    { tool: "Edit", input: { file_path: path.join(sibling, "written.txt"), old_string: "fixture", new_string: "edited" } }],
  // The parent enters another Worktree while its sub-agent runs.
  "parent-moves": () => [delegate("child-stays", background), until("parent-before-move", "child-before-move.end"), enter(sibling), report("parent-after-move")],
  "child-stays": () => [report("child-before-move"), until("child-during-move", "parent-after-move.end"), report("child-after-move")],
  // An isolated sub-agent leaves its own worktree, by `cd`, by file and by tool.
  "parent-isolated-leaves": () => [delegate("child-isolated", { isolation: "worktree", run_in_background: false })],
  "child-isolated": () => [report("child-isolated-start"), inDir(sibling, report("child-isolated-cd")), write("isolated.txt"), enter(managed), report("child-isolated-entered"), enter(sibling), report("child-isolated-after")],
  // A sub-agent that shares its parent's directory asks to enter a Worktree.
  "parent-child-enters": () => [delegate("child-enters"), report("parent-after-child")],
  "child-enters": () => [enter(managed), report("child-entered"), enter(sibling), report("child-after-refusal")],
  // A sub-agent starts one of its own, in the foreground and the background.
  "parent-nested": () => [report("lead-env"), delegate("child-nests")],
  "child-nests": () => [report("child-env"), delegate("grandchild"), report("child-after-nested")],
  grandchild: () => [report("grandchild-env")],
  "parent-nested-bg": () => [delegate("child-nests-bg", background)],
  "child-nests-bg": () => [report("child-nests-bg"), delegate("grandchild-bg", background)],
  "grandchild-bg": () => [report("grandchild-bg", 3000)],
  // The metadata file across a resume in the same process and, from
  // `parent-resumes-again`, in the process that resumes the session.
  "parent-resumes": () => [delegate("child-resumed"), send("SPIKE:child-again")],
  "child-resumed": () => [report("child-first")],
  "child-again": () => [report("child-again")],
  "parent-resumes-again": () => [send("SPIKE:child-in-new-process")],
  "child-in-new-process": () => [report("child-in-new-process")],
  // A nested sub-agent resumed by the sub-agent that started it, then by the
  // main session, which could each be recorded as its parent.
  "parent-nested-resumes": () => [delegate("child-resumes-nested"), send("SPIKE:grandchild-by-main", "$GRANDCHILD"), until("parent-waits-nested", "grandchild-by-main.end")],
  "child-resumes-nested": () => [delegate("grandchild-resumed"), send("SPIKE:grandchild-by-child"), until("child-waits-nested", "grandchild-by-child.end")],
  "grandchild-resumed": () => [report("grandchild-resumed")],
  "grandchild-by-child": () => [report("grandchild-by-child")],
  "grandchild-by-main": () => [report("grandchild-by-main")],
  // The parent is already in a Worktree, so its sub-agent starts in one.
  "parent-in-worktree": () => [enter(sibling), delegate("child-in-worktree"), report("parent-stayed")],
  "child-in-worktree": () => [report("child-in-worktree"), enter(managed), report("child-in-managed"), enter(sibling), report("child-back")],
  // ... in one Claude Code manages, from which it asks for another.
  "parent-in-managed": () => [enter(managed), delegate("child-from-managed"), report("parent-stayed-managed")],
  "child-from-managed": () => [report("child-from-managed"), enter(second), report("child-in-second")],
  // ... across a SubagentStop that comes before the sub-agent has finished,
  "parent-interim": () => [delegate("child-interim", background)],
  "child-interim": () => [bash(`${process.execPath} ${commandScript} child-background 4000`, background)],
  // ... and a stop with TaskStop.
  "parent-stops": () => [delegate("child-stopped", background), until("parent-before-stop", "child-held.start"), { tool: "TaskStop", input: { task_id: "$AGENT_ID" } }, report("parent-after-stop")],
  "child-stopped": () => [report("child-held", 60000)],
  // The transcript while the sub-agent runs one long command, then others.
  "parent-transcript": () => [delegate("child-transcript")],
  "child-transcript": () => [report("child-short"), report("child-long", 8000), write("transcript.txt")],
  // A start hook that waits for the metadata file, in the foreground and the
  // background.
  "parent-waits": () => [delegate("child-waited"), delegate("child-waited-bg", background)],
  "child-waited": () => [report("child-waited")],
  "child-waited-bg": () => [report("child-waited-bg")],
  // Each launch mode: a sub-agent that works in the sibling and nests, naming
  // a `cwd` the schema does not offer.
  ...Object.fromEntries(modes.flatMap((mode) => [
    [`${mode}-lead`, () => [report(`${mode}-lead`), delegate(`${mode}-child`, {})]],
    [`${mode}-child`, () => [report(`${mode}-child`), inDir(sibling, report(`${mode}-child-cd`)), write(`${mode}.txt`), delegate(`${mode}-grandchild`, { cwd: sibling })]],
    [`${mode}-grandchild`, () => [report(`${mode}-grandchild`)]],
  ])),
};
const textParts = (content) => typeof content === "string" ? [content] : (content ?? []).filter((part) => part.type === "text").map((part) => part.text ?? "");
const parts = (message, type) => Array.isArray(message.content) ? message.content.filter((part) => part.type === type) : [];
const resultText = (part) => typeof part.content === "string" ? part.content : (part.content ?? []).map((item) => item.text ?? "").join(" ");
const described = new Set();
let unavailable = [];
// A nested sub-agent's id, which no result tells the main session.
let grandchild = null;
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
  const tools = payload.tools?.map((tool) => tool.name) ?? [];
  let label = null;
  let trigger = -1;
  messages.forEach((message, index) => {
    if (message.role !== "user") return;
    // A delivered report can quote the prompt it answers, and an auto-mode
    // sub-agent's text its parent's prompt, so neither starts a turn.
    const found = [...textParts(message.content).join("\n").matchAll(/SPIKE:([a-z0-9-]+)/g)].map((match) => match[1])
      .filter((name) => !(req.headers["x-claude-code-agent-id"] && name.endsWith("-lead"))).at(-1);
    if (found && found !== label) { label = found; trigger = index; }
  });
  const since = messages.slice(trigger + 1);
  const uses = since.flatMap((message) => parts(message, "tool_use"));
  // A tool Claude Code defers is loaded with ToolSearch first, as a model
  // reading the deferred-tool list does; that call is not a step.
  const searches = uses.filter((use) => use.name === "ToolSearch");
  const results = since.flatMap((message) => parts(message, "tool_result")).filter((part) => !searches.some((use) => use.id === part.tool_use_id));
  const agentId = messages.flatMap((message) => parts(message, "tool_result")).map((part) => resultText(part).match(/agentId: ([a-z0-9]+)/)?.[1]).filter(Boolean).at(-1);
  const sequence = label && tools.length ? sequences[label]?.() ?? [] : [];
  let step = sequence[results.length] ?? null;
  // In auto mode a sub-agent hands its report back with a tool.
  if (!step && sequence.length && tools.includes("SubagentHandback") && !uses.some((use) => use.name === "SubagentHandback")) step = { tool: "SubagentHandback", input: { message: "Fixture report." } };
  if (label === "grandchild-resumed") grandchild = req.headers["x-claude-code-agent-id"];
  if (step) step = JSON.parse(JSON.stringify(step).replaceAll("$AGENT_ID", agentId ?? "none").replaceAll("$GRANDCHILD", grandchild ?? "none"));
  const query = step && !tools.includes(step.tool) ? `select:${step.tool}` : null;
  const load = query && tools.includes("ToolSearch") && !searches.some((use) => use.input?.query === query);
  const call = load ? { tool: "ToolSearch", input: { query, max_results: 1 } } : query ? null : step;
  if (query && !load) unavailable.push(`${label} step ${results.length}: ${step.tool}`);
  // The tool's parameters as each conversation is first offered them.
  const agentTool = payload.tools?.find((tool) => tool.name === "Agent");
  const schema = agentTool && !described.has(label) ? { parameters: Object.keys(agentTool.input_schema?.properties ?? {}), additionalProperties: agentTool.input_schema?.additionalProperties ?? null } : undefined;
  if (tools.length) described.add(label);
  const lastText = textParts(messages.at(-1)?.content).join(" ");
  const classifier = !tools.length && /<severity>/.test(lastText);
  // What became of the previous call, where the harness may refuse one. A
  // successful result can quote a description or a report, so only a refusal
  // and a move keep their text.
  const last = results.at(-1);
  const previous = last && uses.find((use) => use.id === last.tool_use_id);
  const outcome = previous && (last.is_error || ["Agent", "EnterWorktree", "SendMessage", "TaskStop"].includes(previous.name))
    ? { tool: previous.name, isError: Boolean(last.is_error), text: last.is_error || previous.name === "EnterWorktree" ? resultText(last).slice(0, 400) : undefined } : undefined;
  // The API headers in which Claude Code names the agent a request is for.
  trace("model.request", { label, step: results.length, tool: call?.tool ?? null, inputKeys: call ? Object.keys(call.input) : undefined, unavailable: query && !load ? step.tool : undefined, classifier,
    agent: req.headers["x-claude-code-agent-id"] ?? null, parentAgent: req.headers["x-claude-code-parent-agent-id"] ?? null,
    toolCount: tools.length, agentTool: agentTool ? undefined : tools.length ? false : undefined, schema, outcome });
  const message = { id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model ?? "fixture", stop_sequence: null };
  if (!payload.stream) {
    const stopped = classifier && Boolean(payload.stop_sequences?.includes("</severity>"));
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ ...message, content: [{ type: "text", text: classifier ? `<severity>5${stopped ? "" : "</severity>"}` : "Fixture complete." }],
      stop_reason: stopped ? "stop_sequence" : "end_turn", stop_sequence: stopped ? "</severity>" : null, usage: { input_tokens: 10, output_tokens: 4 } }));
    return;
  }
  const sse = (event, data) => res.write(`event: ${event}\ndata: ${JSON.stringify({ type: event, ...data })}\n\n`);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse("message_start", { message: { ...message, content: [], stop_reason: null, usage: { input_tokens: 10, output_tokens: 1 } } });
  sse("content_block_start", { index: 0, content_block: call ? { type: "tool_use", id: `toolu_${label}_${records.length}`, name: call.tool, input: {} } : { type: "text", text: "" } });
  sse("content_block_delta", { index: 0, delta: call ? { type: "input_json_delta", partial_json: JSON.stringify(call.input) } : { type: "text_delta", text: "Fixture complete." } });
  sse("content_block_stop", { index: 0 });
  sse("message_delta", { delta: { stop_reason: call ? "tool_use" : "end_turn", stop_sequence: null }, usage: { output_tokens: 4 } });
  sse("message_stop", {});
  res.end();
});
env.ANTHROPIC_BASE_URL = model.url;

// Every hook event a sub-agent could appear in, including the tool hooks and
// CwdChanged that Dashpot's integration does not subscribe to.
const hookCommand = `${process.execPath} ${path.join(here, "hook.mjs")}`;
const hookEvents = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop", "StopFailure", "SubagentStart", "SubagentStop", "CwdChanged", "SessionEnd"];
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, "settings.json"), JSON.stringify({
  hooks: Object.fromEntries(hookEvents.map((event) => [event, [{ hooks: [{ type: "command", command: hookCommand, timeout: 10 }] }]])),
}, null, 2));
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, ".claude.json"), JSON.stringify({
  hasCompletedOnboarding: true, theme: "dark", bypassPermissionsModeAccepted: true,
  customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] },
  projects: Object.fromEntries([fixture, sibling, managed, second].map((directory) => [directory, { hasTrustDialogAccepted: true, allowedTools: [] }])),
}, null, 2));

// Claude Code's files for each sub-agent, sampled every 50 ms: each change of
// a metadata file and, where a scenario asks, of a transcript's size and time.
const seen = new Map();
let transcripts = false;
const sample = () => {
  const projects = path.join(env.CLAUDE_CONFIG_DIR, "projects");
  let names = [];
  try { names = readdirSync(projects, { recursive: true }); } catch { return; }
  for (const name of names) {
    const agent = name.match(/subagents\/(?:.*\/)?agent-([a-z0-9]+)\.(meta\.json|jsonl)$/);
    if (!agent) continue;
    const file = path.join(projects, name);
    let stat;
    try { stat = statSync(file); } catch { continue; }
    if (agent[2] === "jsonl") {
      const state = `${stat.size} ${stat.mtimeMs}`;
      if (seen.get(file) === state) continue;
      if (transcripts || !seen.has(file)) trace("transcript", { agent: agent[1], file, first: !seen.has(file), size: stat.size, modified: Math.round(stat.mtimeMs) });
      seen.set(file, state);
      continue;
    }
    const found = metadata(file);
    const state = JSON.stringify(found);
    if (seen.get(file) === state) continue;
    trace("metadata", { agent: agent[1], first: !seen.has(file), modified: Math.round(stat.mtimeMs), ...found });
    seen.set(file, state);
  }
};
const sampler = setInterval(sample, 50);

const bypass = ["--dangerously-skip-permissions", "--model", "fixture-model"];
const auto = ["--permission-mode", "auto", "--model", "fixture-model"];
const waitFor = async (predicate, label, timeout = 90000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const found = predicate(); if (found) return found; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};
const claude = async (args, timeout = 120000) => {
  const child = spawn(launcher, args, { cwd: fixture, env, stdio: ["ignore", "pipe", "pipe"] });
  let stdout = "";
  let stderr = "";
  child.stdout.on("data", (chunk) => { stdout += chunk; });
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  const timer = setTimeout(() => child.kill("SIGTERM"), timeout);
  const [status, signal] = await once(child, "exit");
  clearTimeout(timer);
  trace("action.claude", { args, pid: child.pid, status, signal, stderr: stderr.slice(-600) });
  return { status, signal, stdout };
};
const print = async (label, args = bypass) => {
  const { status, stdout } = await claude(["-p", `SPIKE:${label}`, "--output-format", "json", ...args]);
  assert.equal(status, 0, `${label} exited ${status}`);
  // Late hooks from a background sub-agent land inside their scenario.
  await delay(2000);
  return JSON.parse(stdout).session_id;
};
const hooks = (from, event) => records.slice(from).filter((record) => record.kind === "hook" && record.event === event);
// A session that outlives its turn has done its part once the sub-agent and
// the one it started have both stopped, and the parent's last turn is over.
const settled = async (from, mode) => {
  await waitFor(() => records.slice(from).some((record) => record.kind === "command" && record.label === `${mode}-grandchild` && record.phase === "end"), `${mode} grandchild`);
  await waitFor(() => new Set(hooks(from, "SubagentStop").map((record) => record.payload.agent_id)).size >= 2, `${mode} SubagentStops`);
  await delay(4000);
};
const interactive = async (mode, args) => {
  const from = records.length;
  const child = spawn("script", ["-qfec", [launcher, ...args].join(" "), "/dev/null"],
    { cwd: fixture, env: { ...env, TERM: "xterm-256color", COLUMNS: "120", LINES: "40" }, stdio: ["pipe", "ignore", "ignore"] });
  let exited = false;
  child.on("exit", () => { exited = true; });
  const type = async (text) => { child.stdin.write(text); await delay(400); child.stdin.write("\r"); };
  await waitFor(() => hooks(from, "SessionStart").length, `${mode} SessionStart`);
  await delay(3000);
  await type(`SPIKE:${mode}-lead`);
  await settled(from, mode);
  await type("/exit");
  await delay(1500);
  if (!exited) child.stdin.write("\r");
  await waitFor(() => exited, `${mode} exit`, 20000);
};

const run = {
  // The second process resumes the first one's session, then its sub-agent.
  "parent-resumes": async () => {
    const session = await print("parent-resumes");
    trace("resumed", { session });
    await print("parent-resumes-again", ["--resume", session, ...bypass]);
  },
  "parent-nested": async () => {
    await print("parent-nested");
    compare("command lead-env", "command child-env");
    compare("command child-env", "command grandchild-env");
    compare("hook PostToolUse lead-env", "hook PostToolUse child-env");
  },
  "parent-transcript": async () => {
    transcripts = true;
    try { await print("parent-transcript"); } finally { transcripts = false; }
  },
  "parent-waits": async () => {
    env.SPIKE_METADATA_WAIT = "3000";
    try { await print("parent-waits"); } finally { delete env.SPIKE_METADATA_WAIT; }
  },
  "print-auto": () => print("print-auto-lead", auto),
  interactive: () => interactive("interactive", bypass),
  "interactive-auto": () => interactive("interactive-auto", auto),
  bg: async () => {
    const from = records.length;
    const { status } = await claude(["--bg", "SPIKE:bg-lead", "--name", "bg", ...bypass], 60000);
    assert.equal(status, 0, `--bg exited ${status}`);
    await settled(from, "bg");
  },
};
const scenarios = ["parent-root", "parent-cd-nested", "parent-cd-sibling", "parent-enter", "parent-isolated", "parent-child-cd-alone", "parent-bg",
  "parent-cwd", "parent-files", "parent-moves", "parent-isolated-leaves", "parent-child-enters", "parent-nested", "parent-nested-bg",
  "parent-resumes", "parent-nested-resumes", "parent-in-worktree", "parent-in-managed", "parent-interim", "parent-stops", "parent-transcript", "parent-waits", ...modes]
  .filter((name) => !process.env.SPIKE_ONLY || process.env.SPIKE_ONLY.split(",").includes(name));
// Every process whose environment names this fixture, so no other Claude Code
// session is ever signalled.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`SPIKE_GATES=${gates}`) ? [describe(Number(name))] : []; } catch { return []; }
});

try {
  trace("environment", { version, platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version, fixture, nested, sibling, managed, second, scenarios, hookEvents,
    head: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    sourceSHA256: Object.fromEntries(["run.mjs", "hook.mjs", "command.mjs", "metadata.mjs", "ancestry.mjs"].map((file) =>
      [file, createHash("sha256").update(readFileSync(path.join(here, file))).digest("hex")])) });
  for (const name of scenarios) {
    trace("scenario", { name });
    unavailable = [];
    let error = null;
    try {
      await (run[name] ?? (() => print(name)))();
      assert(!unavailable.length, `a tool the scenario calls was not offered: ${unavailable.join("; ")}`);
    } catch (failure) {
      process.exitCode = 1;
      error = retained(failure?.message ?? failure).slice(0, 600);
      console.log(`Scenario ${name} failed: ${failure}`);
    }
    sample();
    trace("worktrees", { list: git("worktree", "list", "--porcelain").toString() });
    trace("scenario.end", { name, ok: !error, error });
  }
} finally {
  // `--any` names the supervisor of this configuration directory, the
  // fixture's own.
  if (scenarios.includes("bg")) await claude(["daemon", "stop", "--any"], 30000).catch(() => {});
  await delay(1000);
  for (const entry of fixtureProcesses()) { try { process.kill(entry.pid, "SIGKILL"); } catch {} }
  await delay(500);
  clearInterval(sampler);
  trace("done", { remaining: fixtureProcesses().map((entry) => entry.pid) });
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  console.log(`Trace: ${tracePath}`);
}
