// Asking experiment for Issue #531: what Dashpot shows of a Claude Code session
// at a permission prompt, with the mod `dashpot integrate claude-code` installs.
// Drives a pinned Claude Code binary against a loopback model, with an isolated
// configuration directory that a non-editable Dashpot install integrated. It
// runs in a network namespace that has only loopback, and its login is made up.
// Beside each answer it types, the runner keeps every change of the session's
// hook record and what `dashpot --json` says; the verifier compares the two.
//
// Usage: node run.mjs <directory of retained binaries> <version> <Dashpot install's bin directory> [part ...]
// Launch it outside every harness session, in the namespace, with TMPDIR a
// private directory:
//   setsid -f unshare -Un --map-current-user --keep-caps sh -c '
//     ip link set lo up
//     exec setpriv --ambient-caps=-all --inh-caps=-all --bounding-set=-all node run.mjs ...'
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { execFile, execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../claude-162/ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const tmpParent = os.tmpdir();
assert(tmpParent !== "/tmp", "Set TMPDIR to a private directory: the trace scrubs its path");
assert.equal(readFileSync("/proc/net/route", "utf8").trim().split("\n").length, 1, "Run this in a network namespace with only loopback");
const [versions, expectedVersion, install, ...chosen] = process.argv.slice(2);
assert(versions && path.isAbsolute(versions) && expectedVersion && install && path.isAbsolute(install), "Pass the directory of retained binaries, the version and the Dashpot install's bin directory");
const host = ancestry(process.ppid, 64, 1).find((entry) => entry.comm === "claude" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!host, `Run this outside every Claude Code session: pid ${host?.pid} is ${host?.comm}`);
for (const key of ["CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID"]) assert(!process.env[key], `Run this from a scrubbed environment: ${key} is set`);

const root = mkdtempSync(path.join(tmpParent, "dashpot-claude-531a-"));
// Claude Code's sockets need a short path, or it falls back to a shared one.
const runtime = mkdtempSync("/tmp/dp531a-");
console.log(`Isolated fixture: ${root} (runtime ${runtime})`);
const fixture = path.join(root, "repository");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const dashed = (directory) => directory.replace(/[^A-Za-z0-9]/g, "-");
const retained = (text) => text.replaceAll(root, "$ROOT").replaceAll(dashed(root), "$ROOT").replaceAll(runtime, "$RUNTIME").replaceAll(path.dirname(install), "$INSTALL")
  .replaceAll(tmpParent, "$TMPDIR").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};

const binary = path.join(versions, expectedVersion);
const launcher = path.join(root, "claude", "claude");
mkdirSync(path.dirname(launcher));
symlinkSync(binary, launcher);
const dashpot = path.join(install, "dashpot");
const helper = path.join(install, "dashpot-claude-code-hook");
const env = {
  PATH: `${path.dirname(launcher)}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "xdg-config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  XDG_RUNTIME_DIR: runtime,
  TMPDIR: path.join(root, "tmp"),
  CLAUDE_CONFIG_DIR: path.join(root, "configuration"),
  ANTHROPIC_API_KEY: "fixture-unused",
  DISABLE_AUTOUPDATER: "1",
  DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
  TERM: "xterm-256color",
};
for (const dir of [fixture, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, env.CLAUDE_CONFIG_DIR]) mkdirSync(dir, { recursive: true });
const version = execFileSync(binary, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);

// A Dashpot Project with a markdown Issue Source.
mkdirSync(path.join(fixture, ".dashpot"));
mkdirSync(path.join(fixture, "issues"));
mkdirSync(path.join(fixture, "nested"));
writeFileSync(path.join(fixture, "nested", "README.md"), "Nested\n");
writeFileSync(path.join(fixture, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "Fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
writeFileSync(path.join(fixture, "issues", "issue-1.md"), `---\n${JSON.stringify({ id: "I_fixture_1", number: 1, reference: "issue-1", state: "open", stateReason: null, labels: [], assignees: [], author: "fixture", relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null, createdAt: "2026-10-01T00:00:00Z", updatedAt: "2026-10-01T00:00:00Z", closedAt: null })}\n---\n# Fixture Issue\n\nBody.\n`);
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");
const linked = path.join(root, "linked");
git("worktree", "add", linked, "-b", "linked");

// The fixture model: the latest `SPIKE:<label>` text selects a sequence whose
// steps are answered one by one. A task notification ends the turn it wakes.
const slow = path.join(here, "..", "claude-531-mod", "slow.sh");
const command = path.join(here, "..", "claude-162", "command.mjs");
const marks = path.join(root, "marks");
mkdirSync(marks);
// `node` is allowed by a rule; `bash` is not, so it raises the prompt.
const allowed = (label, hold) => ({ tool: "Bash", input: { command: `node ${command} ${label} ${hold}`, description: "Fixture step", timeout: 300000 } });
const ask = (mark, seconds = 0) => ({ tool: "Bash", input: { command: `bash ${slow} ${path.join(marks, mark)} ${seconds}`, description: "Fixture ask", timeout: 300000 } });
const delegate = (child) => ({ tool: "Agent", input: { description: `Fixture ${child}`, prompt: `SPIKE:${child}`, subagent_type: "general-purpose", run_in_background: true } });
const sequences = {
  // One prompt, whose command runs on for a while once it is allowed.
  ask: (tag) => [ask(tag, 6)],
  // A background Sub-agent's prompt, and one of the session's own beside it.
  child: (tag) => [delegate(`ask-${tag}`)],
  both: (tag) => [delegate(`ask-${tag}b`), ask(`${tag}a`, 6)],
  // A Sub-agent's prompt that is still open when the session's own turn ends.
  across: (tag) => [delegate(`ask-${tag}`), allowed(tag, 6000)],
  // A prompt after the shell has moved below the repository's root.
  moved: (tag) => [{ tool: "Bash", input: { command: "cd nested", description: "Fixture move" } }, ask(tag, 1)],
  // A prompt after the session has entered a linked Worktree, with the tool
  // Claude Code defers loaded first, as a model does.
  entered: (tag) => [{ tool: "ToolSearch", input: { query: "select:EnterWorktree", max_results: 1 } }, { tool: "EnterWorktree", input: { path: linked } }, ask(tag, 1)],
  // Several, one after the other.
  several: (tag) => [1, 2, 3].map((n) => ask(`${tag}-${n}`)),
  steady: (tag) => [allowed(tag, 5000)],
};
const planned = (label) => { const [name, ...rest] = label?.split("-") ?? []; return sequences[name]?.(rest.join("-")); };
const body = async (req) => { let raw = ""; for await (const chunk of req) raw += chunk; return raw ? JSON.parse(raw) : {}; };
const respond = async (req, res) => {
  const payload = await body(req);
  if (!new URL(req.url, "http://fixture").pathname.endsWith("/messages")) {
    res.writeHead(404, { "content-type": "application/json" });
    res.end(JSON.stringify({ type: "error", error: { type: "not_found_error", message: "fixture" } }));
    return;
  }
  const messages = payload.messages ?? [];
  const tools = payload.tools?.map((tool) => tool.name) ?? [];
  let label = null;
  let latestUser = -1;
  messages.forEach((message, index) => {
    if (message.role !== "user") return;
    for (const part of typeof message.content === "string" ? [{ type: "text", text: message.content }] : message.content ?? []) {
      if (part.type !== "text") continue;
      const match = part.text?.includes("<task-notification>") ? [null, "wake"] : part.text?.match(/SPIKE:([a-z0-9-]+)/);
      if (match) { label = match[1]; latestUser = index; }
    }
  });
  const answered = messages.slice(latestUser + 1).filter((message) => message.role === "assistant" && Array.isArray(message.content) && message.content.some((part) => part.type === "tool_use")).length;
  const call = tools.includes("Bash") ? planned(label)?.[answered] : undefined;
  const content = call ? [{ type: "tool_use", id: `toolu_${randomUUID().replaceAll("-", "")}`, name: call.tool, input: call.input }] : [{ type: "text", text: "Fixture complete." }];
  const message = { id: `msg_${randomUUID()}`, type: "message", role: "assistant", model: payload.model ?? "fixture", stop_sequence: null };
  const reason = call ? "tool_use" : "end_turn";
  if (!payload.stream) {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ ...message, content, stop_reason: reason, usage: { input_tokens: 10, output_tokens: 4 } }));
    return;
  }
  const sse = (event, data) => res.write(`event: ${event}\ndata: ${JSON.stringify({ type: event, ...data })}\n\n`);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse("message_start", { message: { ...message, content: [], stop_reason: null, usage: { input_tokens: 10, output_tokens: 1 } } });
  content.forEach((block, index) => {
    const use = block.type === "tool_use";
    sse("content_block_start", { index, content_block: use ? { ...block, input: {} } : { type: "text", text: "" } });
    sse("content_block_delta", { index, delta: use ? { type: "input_json_delta", partial_json: JSON.stringify(block.input) } : { type: "text_delta", text: block.text } });
    sse("content_block_stop", { index });
  });
  sse("message_delta", { delta: { stop_reason: reason, stop_sequence: null }, usage: { output_tokens: 4 } });
  sse("message_stop", {});
  res.end();
};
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
const model = await listen(respond);
const hooks = [];
const sink = await listen(async (req, res) => { hooks.push(await body(req)); res.end("{}"); });
env.SPIKE_SINK = sink.url;

const configure = (directory) => {
  mkdirSync(directory, { recursive: true });
  const handler = { type: "command", command: `${process.execPath} ${path.join(here, "hook.mjs")}`, timeout: 60 };
  writeFileSync(path.join(directory, "settings.json"), JSON.stringify({ env: { ANTHROPIC_BASE_URL: model.url }, permissions: { allow: ["Bash(node:*)", "Bash(cd:*)", "Agent"] }, hooks: { PermissionRequest: [{ hooks: [handler] }] } }, null, 2));
};
const known = JSON.stringify({ hasCompletedOnboarding: true, theme: "dark", customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] }, projects: { [fixture]: { hasTrustDialogAccepted: true, allowedTools: [] } } }, null, 2);
configure(env.CLAUDE_CONFIG_DIR);
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, ".claude.json"), known);
// Claude Code's default directory, for the one part that sets no variable.
const byDefault = { ...env };
delete byDefault.CLAUDE_CONFIG_DIR;
configure(path.join(env.HOME, ".claude"));
writeFileSync(path.join(env.HOME, ".claude.json"), known);

const run = (file, args, set = env) => new Promise((resolve) => execFile(file, args, { cwd: fixture, env: set, maxBuffer: 1 << 26, timeout: 60000 }, (error, stdout, stderr) => resolve({ exit: error?.code ?? 0, stdout, stderr })));
const said = async (name, file, args, set) => { const { exit, stdout, stderr } = await run(file, args, set); return trace("command", { name, exit, lines: `${stdout}${stderr}`.trim().split("\n") }); };
const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const mod = "src/dashpot/plugins/claude-code";
const sources = ["scripts/experiments/claude-162/ancestry.mjs", "scripts/experiments/claude-162/command.mjs", "scripts/experiments/claude-531-mod/slow.sh", "scripts/experiments/claude-531-asking/hook.mjs", "scripts/experiments/claude-531-asking/run.mjs",
  `${mod}/.claude-plugin/plugin.json`, `${mod}/hooks/hooks.json`, `${mod}/hooks/register.js`, "src/dashpot/sessions/hook_publish.py", "src/dashpot/sessions/hook_records.py", "src/dashpot/sessions/integrate/claude_code_mod.py"];
trace("environment", { version, platform: os.platform(), node: process.version, binarySHA256: sha(binary), flags: Object.keys(env).filter((key) => /^(DISABLE|CLAUDE_CODE)_/.test(key)),
  sourceSHA256: Object.fromEntries(sources.map((file) => [file, sha(path.join(checkout, file))])) });

// Every process whose environment names the fixture, so the operator's own
// Claude Code sessions are never observed or signalled.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`HOME=${root}`) ? [describe(Number(name))] : []; } catch { return []; }
});
const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const found = await predicate(); if (found) return found; await delay(10); }
  throw new Error(`Timed out: ${label}`);
};
const stripAnsi = (text) => text.replace(/\u001b\[[0-9;?>]*[ -\/]*[@-~]/g, " ").replace(/\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)/g, "");
const terminals = [];
const terminal = (args, set) => {
  const child = spawn("script", ["-qfec", `stty cols 120 rows 40; exec ${launcher} ${args.join(" ")}`, "/dev/null"], { cwd: fixture, env: set, stdio: ["pipe", "pipe", "ignore"] });
  const state = { child, output: "" };
  child.stdout.on("data", (chunk) => { state.output += chunk; });
  state.screen = (from = 0) => stripAnsi(state.output.slice(from)).replace(/\s+/g, " ");
  state.key = (text) => { const at = Date.now(); child.stdin.write(text); state.from = state.output.length; return at; };
  state.close = async () => {
    if (child.exitCode !== null || child.signalCode !== null) return;
    child.kill("SIGTERM");
    await Promise.race([once(child, "exit"), delay(10000)]);
  };
  terminals.push(state);
  return state;
};

// What Dashpot keeps of a session, sampled until it is told to stop.
// A session that entered the linked Worktree is kept there.
const stores = [fixture, linked].map((checkout) => path.join(checkout, ".dashpot", "state", "sessions"));
const stored = (session) => {
  const found = [];
  for (const store of stores) for (const name of existsSync(store) ? readdirSync(store) : []) {
    if (!name.endsWith(".json")) continue;
    try { const record = JSON.parse(readFileSync(path.join(store, name), "utf8")); if (record.sessionId === session) found.push(record); } catch {}
  }
  return found.sort((left, right) => Date.parse(right.lastActivityAt) - Date.parse(left.lastActivityAt))[0] ?? null;
};
const told = (record) => record && { event: record.event, state: record.state, asks: Object.entries(record.permissionAsks ?? {}).map(([id, entry]) => ({ id, agentId: entry.agentId ?? null })),
  subagents: record.liveSubagents.length, turn: record.turnStartedAt !== null, cwd: record.cwd, pid: record.sessionProcess?.identity?.pid ?? record.sessionProcess?.pid ?? null };
const sampling = (opened) => {
  let last;
  const timer = setInterval(() => {
    const seen = told(stored(opened.session));
    const text = JSON.stringify(seen);
    if (text !== last) opened.kept.push({ at: Date.now(), record: seen });
    last = text;
  }, 20);
  return () => clearInterval(timer);
};
const observe = async (opened, moment) => {
  const at = Date.now();
  const { exit, stdout } = await run(dashpot, ["--json"]);
  const rows = exit ? [] : JSON.parse(stdout).agentRuns.filter((row) => row.id.includes(opened.session) || row.processOrSession.endsWith(`pid ${opened.pid}`));
  const seen = { moment, at, exit, rows: rows.map(({ state, askedAt, turnStartedAt }) => ({ state, askedAt, turnStartedAt })) };
  opened.observed.push(seen);
  return seen;
};
const outcomes = (session) => {
  const logs = [fixture, linked].map((checkout) => path.join(checkout, ".dashpot", "state", "events"));
  return logs.flatMap((events) => (existsSync(events) ? readdirSync(events) : []).flatMap((file) => readFileSync(path.join(events, file), "utf8").trim().split("\n").map((line) => JSON.parse(line))))
    .filter((event) => event["event.name"] === "hook.outcome" && event["dashpot.agent_session.id"] === session).map((event) => event["dashpot.hook.event"]);
};
const open = async (scenario, { session = randomUUID(), args, set = {}, base = env } = {}) => {
  const client = terminal([...(args ?? ["--session-id", session]), "--permission-mode", "manual", "--model", "fixture-model"], { ...base, ...set });
  const opened = { scenario, session, client, asks: [], kept: [], observed: [] };
  opened.stop = sampling(opened);
  await delay(5000);
  opened.pid = told(stored(session))?.pid;
  opened.began = client.screen().slice(-700);
  return opened;
};
const settle = async (opened, extra = {}) => {
  opened.stop();
  trace("session", { scenario: opened.scenario, session: opened.session, pid: opened.pid, began: opened.began, asks: opened.asks, kept: opened.kept, observed: opened.observed, helperRuns: outcomes(opened.session), ...extra });
};
const submit = async (opened, label) => { opened.client.key(`SPIKE:${label}`); await delay(400); return opened.client.key("\r"); };
const stamp = (mark, end) => { const file = path.join(marks, `${mark}.${end}`); const text = existsSync(file) ? readFileSync(file, "utf8").trim() : ""; return text ? Number(text) : null; };
const asked = (mark, timeout = 60000) => waitFor(() => hooks.find((hook) => hook.event === "PermissionRequest" && hook.mark === mark), `${mark} asked`, timeout);
const PROMPT = /proceed\?.*?1\. ?Yes/;
const keyFor = (how, screen) => how === "escaped" ? "\u001b" : how === "denied" ? [...screen.matchAll(/(\d)\. ?No\b/g)].at(-1)?.[1] ?? "3" : "1";
// Answer the prompt on the screen, `hold` ms after its hook ran, and say when.
const answer = async (opened, mark, how = "allowed", hold = 3000) => {
  const hook = await asked(mark);
  await delay(hold);
  await observe(opened, `${mark} open`);
  const before = opened.client.screen(opened.client.from);
  const entry = { mark, how, agent: hook.agent, hookAt: hook.at, hookCwd: hook.cwd, drawn: PROMPT.test(before), answeredAt: opened.client.key(keyFor(how, before)) };
  opened.asks.push(entry);
  await delay(1500);
  await observe(opened, `${mark} answered`);
  entry.startedAt = stamp(mark, "start");
  return entry;
};

const parts = {
  // The main session's own prompt, allowed, denied and left with Esc.
  async answers() {
    for (const how of ["allowed", "denied", "escaped"]) {
      const opened = await open(`main-${how}`);
      await observe(opened, "before");
      await submit(opened, `ask-${how}`);
      await answer(opened, how, how);
      await delay(how === "allowed" ? 8000 : 3000);
      await observe(opened, "after");
      await settle(opened);
      await opened.client.close();
    }
  },
  // A background Sub-agent's prompt: with the session's own turn over, with
  // that turn ending while the prompt is open, and beside a second prompt.
  async children() {
    for (const [scenario, label, marks] of [["child-idle", "child-idle", ["idle"]], ["child-across", "across-over", ["over"]], ["child-both", "both-two", ["twoa", "twob"]]]) {
      const opened = await open(scenario);
      await submit(opened, label);
      if (marks.length === 1) await answer(opened, marks[0], "allowed", scenario === "child-across" ? 9000 : 3000);
      else {
        // Claude Code draws one at a time: the first answered is the first drawn.
        await Promise.all(marks.map((mark) => asked(mark)));
        await delay(3000);
        await observe(opened, "both open");
        for (const turn of ["first", "second"]) {
          opened.asks.push({ mark: turn, how: "allowed", answeredAt: opened.client.key("1") });
          await delay(1500);
          await observe(opened, `${turn} answered`);
          await delay(500);
        }
        for (const mark of marks) opened.asks.push({ mark, startedAt: stamp(mark, "start"), agent: hooks.find((hook) => hook.mark === mark).agent, hookAt: hooks.find((hook) => hook.mark === mark).at });
      }
      await delay(10000);
      await observe(opened, "after");
      await settle(opened);
      await opened.client.close();
    }
  },
  // Prompts nobody has to answer, several in a row, one after a shell `cd`, one
  // in a linked Worktree the session entered, and a turn with none.
  async kinds() {
    let opened = await open("hook-allowed", { set: { SPIKE_DECIDE: "allow" } });
    await submit(opened, "several-byhook");
    await delay(9000);
    await observe(opened, "after");
    await settle(opened, { ran: [1, 2, 3].map((n) => stamp(`byhook-${n}`, "start") !== null) });
    await opened.client.close();
    opened = await open("several");
    await submit(opened, "several-row");
    for (const n of [1, 2, 3]) await answer(opened, `row-${n}`, "allowed", 2500);
    await delay(3000);
    await observe(opened, "after");
    await settle(opened);
    await opened.client.close();
    opened = await open("moved");
    await submit(opened, "moved-below");
    await answer(opened, "below");
    await delay(4000);
    await observe(opened, "after");
    await settle(opened);
    await opened.client.close();
    opened = await open("entered");
    await submit(opened, "entered-linked");
    // Entering a Worktree outside .claude/worktrees asks first.
    await asked(null);
    await delay(3000);
    await observe(opened, "entering open");
    opened.asks.push({ mark: "entering", how: "allowed", answeredAt: opened.client.key("1") });
    await answer(opened, "linked");
    await delay(4000);
    await observe(opened, "after");
    await settle(opened);
    await opened.client.close();
    opened = await open("steady");
    await submit(opened, "steady-one");
    await delay(3000);
    await observe(opened, "working");
    await delay(5000);
    await observe(opened, "after");
    await settle(opened);
    await opened.client.close();
  },
  // A session killed, or told to stop, while its prompt is open.
  async ends() {
    for (const signal of ["SIGKILL", "SIGTERM"]) {
      const opened = await open(`ended-${signal}`);
      await submit(opened, `ask-${signal.toLowerCase()}`);
      await asked(signal.toLowerCase());
      await delay(3000);
      await observe(opened, "open");
      process.kill(opened.pid, signal);
      await delay(3000);
      await observe(opened, "ended");
      if (signal === "SIGKILL") {
        const again = terminal(["--resume", opened.session, "--permission-mode", "manual", "--model", "fixture-model"], env);
        await delay(5000);
        opened.pid = told(stored(opened.session))?.pid;
        await observe(opened, "resumed");
        await again.close();
      }
      await settle(opened);
      await opened.client.close();
    }
  },
  // A `--bg` session, answered through `claude attach`.
  async background() {
    const { exit } = await run(launcher, ["--bg", "--name", "bg", "--permission-mode", "manual", "--model", "fixture-model", "SPIKE:ask-bg"]);
    const hook = await asked("bg");
    const opened = { scenario: "background", session: hook.session, asks: [], kept: [], observed: [], client: terminal(["attach", hook.session.slice(0, 8)], env) };
    opened.stop = sampling(opened);
    await delay(2000);
    opened.pid = told(stored(hook.session))?.pid;
    await answer(opened, "bg");
    await delay(8000);
    await observe(opened, "after");
    await settle(opened, { exit });
    await opened.client.close();
    await run(launcher, ["stop", hook.session.slice(0, 8)]);
  },
  // Claude Code's own default configuration directory.
  async defaults() {
    await said("integrate default", dashpot, ["integrate", "claude-code"], byDefault);
    const opened = await open("default-directory", { base: byDefault });
    await submit(opened, "ask-default");
    await answer(opened, "default");
    await delay(8000);
    await settle(opened);
    await opened.client.close();
  },
  // The mod turned off, its helper gone, and the integration removed.
  async without() {
    const status = (name) => said(name, dashpot, ["integrate", "claude-code", "--status"]);
    const plain = async (scenario, mark) => {
      const opened = await open(scenario);
      await submit(opened, `ask-${mark}`);
      await answer(opened, mark);
      await delay(8000);
      await observe(opened, "after");
      await settle(opened, { screen: opened.client.screen().match(/dashpot-mod[^│]{0,80}/g) ?? [] });
      await opened.client.close();
    };
    await status("status");
    await said("disable", launcher, ["plugin", "disable", "dashpot-mod@skills-dir"]);
    await status("status disabled");
    await plain("disabled", "off");
    await said("enable", launcher, ["plugin", "enable", "dashpot-mod@skills-dir"]);
    const module = path.join(env.CLAUDE_CONFIG_DIR, "skills", "dashpot-mod", "hooks", "register.js");
    writeFileSync(module, readFileSync(module, "utf8").replace(helper, `${helper}-gone`));
    await status("status helper gone");
    await plain("helper-gone", "gone");
    await said("repair", dashpot, ["integrate", "claude-code"]);
    await status("status repaired");
    await said("remove", dashpot, ["integrate", "claude-code", "--remove"]);
    await said("plugin list removed", launcher, ["plugin", "list"]);
  },
};

const selected = Object.entries(parts).filter(([name]) => !chosen.length || chosen.includes(name));
try {
  await said("integrate", dashpot, ["integrate", "claude-code"]);
  await said("plugin list", launcher, ["plugin", "list"]);
  for (const [name, part] of selected) {
    trace("part", { part: name });
    try { await part(); } catch (error) { trace("part.failed", { part: name, error: String(error).replaceAll("\n", " ").slice(0, 300) }); }
    for (const [index, state] of terminals.entries()) writeFileSync(path.join(root, `terminal-${name}-${index}.txt`), state.output);
    for (const state of terminals.splice(0)) await state.close();
  }
  trace("complete");
} finally {
  await delay(1000);
  for (const signal of ["SIGTERM", "SIGKILL"]) {
    for (const entry of fixtureProcesses()) {
      trace("cleanup.signal", { signal, comm: entry.comm });
      try { process.kill(entry.pid, signal); } catch {}
    }
    await delay(2000);
  }
  trace("cleanup.remaining", { count: fixtureProcesses().length });
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  rmSync(runtime, { recursive: true, force: true });
  console.log(`Metadata trace: ${tracePath}`);
}
