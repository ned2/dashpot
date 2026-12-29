// Credential run for Issue #659, the Claude Code half: which commands of a
// session in a linked Worktree get a credential held in the launching
// terminal's environment, in the main checkout's `settings.local.json`, in a
// `SessionStart` hook's `CLAUDE_ENV_FILE`, in a `--settings` argument or in
// `gh`'s own store; when a supervisor takes a new environment; what command
// lines and files then hold the value, and what Dashpot records of it.
//
// It drives a pinned Claude Code binary against a loopback Messages API and a
// stand-in for GitHub on a private socket, with an isolated home and
// configuration, from a cleared environment that holds synthetic credentials
// only. Every record is a name, a source, a mode, a count or a time: the
// runner refuses to write a synthetic value into its own trace.
//
//   TMPDIR=<private directory> setsid -f node run.mjs <absolute claude binary> [expected version] [scenario ...]
//   node verify.mjs <trace.jsonl>
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry } from "../claude-162/ancestry.mjs";
import { LENGTHS, MARKER, held, redact, sourcesIn, value } from "./values.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const [binary, expectedVersion = "2.1.358", ...chosen] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Claude Code binary");
const parent = os.tmpdir();
assert(parent !== "/tmp", "Set TMPDIR to a private directory outside every Dashpot Project");
const above = ancestry(process.ppid, 64, 1).find((entry) => entry.comm === "claude" || entry.comm.startsWith("codex") || entry.comm === "opencode"
  || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!above, `Run this outside every harness session (for example with \`setsid -f\`): pid ${above?.pid} is ${above?.comm}`);
// Files are created group-writable unless their writer says otherwise, so a
// mode of 0600 is the writer's own.
process.umask(0o002);

const root = mkdtempSync(path.join(parent, "dashpot-claude-659-"));
// Short, since it holds sockets.
const runtime = mkdtempSync(path.join(parent, "r-"));
console.log(`Isolated fixture: ${root} (runtime ${runtime})`);
const main = path.join(root, "repository");
const linked = path.join(root, "linked");
const own = path.join(root, "own");
const configuration = path.join(root, "claude-config");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const escaped = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const slug = (directory) => directory.replace(/[^A-Za-z0-9]/g, "-");
const userName = new RegExp(`\\b${escaped(os.userInfo().username)}\\b`, "g");
const hostName = new RegExp(`\\b${escaped(os.hostname())}\\b`, "g");
const daemonEntry = path.join(`/tmp/cc-daemon-${os.userInfo().uid}`, createHash("sha256").update(configuration).digest("hex").slice(0, 8));
const retained = (text) => redact(String(text)).replaceAll(daemonEntry, "$DAEMON").replaceAll(root, "$ROOT").replaceAll(slug(root), "$ROOT-SLUG").replaceAll(runtime, "$RUNTIME").replaceAll(checkout, "$CHECKOUT")
  .replaceAll(parent, "$TMPDIR").replaceAll(os.homedir(), "~").replace(hostName, "<host>").replace(userName, "<user>");
// An argument that is JSON is named by the values it holds, never quoted.
const shown = (args) => args.map((arg) => arg.startsWith("{") ? `<JSON holding ${sourcesIn(arg).join(", ") || "no value"}>` : arg);
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  const line = retained(JSON.stringify(record));
  assert(!line.includes(MARKER), "a synthetic value reached the trace");
  appendFileSync(tracePath, line + "\n");
  return record;
};
const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const found = await predicate(); if (found) return found; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};

// The launcher is a link to the retained release, which nothing here writes to.
const bin = path.join(root, "bin");
mkdirSync(bin);
symlinkSync(binary, path.join(bin, "claude"));
const python = path.join(checkout, ".venv", "bin", "python");
const base = {
  PATH: `${bin}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"), SHELL: "/bin/bash", TERM: "xterm-256color",
  XDG_CONFIG_HOME: path.join(root, "home", ".config"), XDG_DATA_HOME: path.join(root, "data"), XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"), XDG_RUNTIME_DIR: runtime,
  // No session bus, so `gh` cannot reach the person's keyring.
  DBUS_SESSION_BUS_ADDRESS: `unix:path=${path.join(root, "no-bus")}`,
  TMPDIR: path.join(root, "tmp"), CLAUDE_CODE_TMPDIR: path.join(root, "tmp"), CLAUDE_CONFIG_DIR: configuration,
  ANTHROPIC_API_KEY: "fixture-unused",
  DISABLE_AUTOUPDATER: "1", DISABLE_TELEMETRY: "1", DISABLE_ERROR_REPORTING: "1", DISABLE_BUG_COMMAND: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1", CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
  SPIKE_STOP_PID: String(process.pid), SPIKE_PUBLISHER: path.join(checkout, ".venv", "bin", "dashpot-claude-code-hook"),
};
for (const dir of [main, configuration, base.HOME, base.XDG_CONFIG_HOME, base.XDG_DATA_HOME, base.XDG_CACHE_HOME, base.XDG_STATE_HOME, base.TMPDIR]) mkdirSync(dir, { recursive: true });
const version = execFileSync(binary, ["--version"], { env: base, encoding: "utf8" }).trim();
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);

// A Dashpot Project with two linked Worktrees outside it, as this Repository
// has them. The main checkout's `settings.local.json` sets a credential; one
// linked Worktree has such a file of its own.
mkdirSync(path.join(main, ".dashpot"));
mkdirSync(path.join(main, "issues"));
mkdirSync(path.join(main, "nested"));
writeFileSync(path.join(main, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "Fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
for (const dir of ["issues", "nested"]) writeFileSync(path.join(main, dir, ".gitkeep"), "");
const git = (...args) => execFileSync("git", ["-C", main, ...args], { env: base, stdio: "pipe" });
git("init", "--initial-branch=main");
writeFileSync(path.join(main, ".git", "info", "exclude"), "/.claude/\n/.dashpot/state/\n");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");
git("worktree", "add", "-b", "linked", linked);
git("worktree", "add", "-b", "own", own);
const written = new Set();
const write = (file, text) => { mkdirSync(path.dirname(file), { recursive: true }); writeFileSync(file, text, { mode: 0o600 }); written.add(file); return file; };
for (const [dir, source] of [[main, "local-main"], [own, "local-own"]]) {
  write(path.join(dir, ".claude", "settings.local.json"), JSON.stringify({ env: { DASHPOT_SPIKE_LOCAL_TOKEN: value(source), ...(dir === own ? { DASHPOT_SPIKE_OWN_TOKEN: value(source) } : {}) } }));
}
const inline = JSON.stringify({ env: { DASHPOT_SPIKE_SETTINGS_TOKEN: value("settings-inline") } });
const settingsFile = write(path.join(root, "settings-file.json"), JSON.stringify({ env: { DASHPOT_SPIKE_SETTINGS_TOKEN: value("settings-file") } }));

const listen = async (handler, address) => {
  const server = http.createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    try { await handler(req, res, raw); } catch (error) {
      trace("server.error", { path: req.url, error: String(error?.stack ?? error) });
      if (!res.headersSent) res.writeHead(500);
      res.end();
    }
  });
  server.listen(...(address ? [address] : [0, "127.0.0.1"]));
  await once(server, "listening");
  return server;
};
const answer = (res, status, body, headers = {}) => { res.writeHead(status, { "content-type": "application/json", ...headers }); res.end(JSON.stringify(body)); };
// The probe waits for the answer, so its session is still running while the
// runner reads what Dashpot holds of it.
const sink = await listen((req, res, raw) => {
  const record = JSON.parse(raw);
  trace(req.url.slice(1), { ...record, ...(req.url === "/command" ? { dashpot: recorded().filter((entry) => entry.session === record.session) } : {}) });
  answer(res, 200, {});
});
base.SPIKE_SINK = `http://127.0.0.1:${sink.address().port}`;

// The stand-in for GitHub names the source of the token it was sent as the
// login, so a command's answer says which credential `gh` used. `gh` reaches
// it through the `http_unix_socket` of its own configuration, and has no
// other route.
const githubSocket = path.join(runtime, "github.sock");
const github = await listen((req, res) => {
  const login = sourcesIn(req.headers.authorization ?? "")[0];
  if (!login) return answer(res, 401, { message: "Bad credentials" });
  const scopes = { "x-oauth-scopes": "repo, read:org, gist" };
  if (req.url.endsWith("/graphql")) return answer(res, 200, { data: { viewer: { login } } }, scopes);
  return answer(res, 200, { login }, scopes);
}, githubSocket);
const ownLogin = path.join(base.XDG_CONFIG_HOME, "gh");
const projectLogin = path.join(root, "project-gh");
for (const [dir, source] of [[ownLogin, "gh-own-login"], [projectLogin, "gh-project-login"]]) {
  mkdirSync(dir, { recursive: true });
  writeFileSync(path.join(dir, "config.yml"), `version: "1"\nhttp_unix_socket: ${githubSocket}\n`);
  const login = spawn("gh", ["auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--with-token", "--insecure-storage"], { env: { ...base, GH_CONFIG_DIR: dir }, stdio: ["pipe", "ignore", "pipe"] });
  let stderr = "";
  login.stderr.on("data", (chunk) => { stderr += chunk; });
  login.stdin.end(value(source));
  const [status] = await once(login, "exit");
  const hosts = path.join(dir, "hosts.yml");
  assert(status === 0 && readFileSync(hosts, "utf8").includes(value(source)), `gh auth login: ${retained(stderr)}`);
  written.add(hosts);
}

// The fixture model: the latest `SPIKE:<label>` of a user text names a script,
// and each tool result after it advances the script by a step. A step names
// one tool call; a deferred tool is loaded with ToolSearch first.
const probe = (label) => ({ tool: "Bash", input: { command: `node ${path.join(here, "command.mjs")} ${label}`, description: "Fixture step", timeout: 60000 } });
const delegate = (label) => ({ tool: "Agent", input: { description: "Fixture child", prompt: `SPIKE:${label}`, subagent_type: "general-purpose" } });
const cd = (directory) => ({ tool: "Bash", input: { command: `cd ${directory}`, description: "Fixture step" } });
const enter = (input) => ({ tool: "EnterWorktree", input });
const leave = () => ({ tool: "ExitWorktree", input: { action: "keep" } });
const moves = (label) => [cd(path.join(main, "nested")), probe(`${label}-nested`), cd(main), enter({ path: own }), probe(`${label}-entered`), leave(), probe(`${label}-left`),
  enter({ name: `${label}-managed` }), probe(`${label}-managed`), leave()];
// A label with no script of its own runs one probe under its own name.
const script = (label) => label.endsWith("-with-child") ? [probe(label), delegate(`${label}-child`)] : label.startsWith("move-") ? moves(label) : [probe(label)];
const model = await listen(async (req, res, raw) => {
  if (!req.url.split("?")[0].endsWith("/messages")) return answer(res, 404, { type: "error", error: { type: "not_found_error", message: "fixture" } });
  const payload = JSON.parse(raw);
  const messages = payload.messages ?? [];
  const tools = (payload.tools ?? []).map((tool) => tool.name);
  let latest = -1;
  let label = null;
  messages.forEach((message, index) => {
    if (message.role === "assistant") return;
    const texts = typeof message.content === "string" ? [message.content] : message.content.filter((part) => part.type === "text").map((part) => part.text);
    const found = [...texts.join("\n").matchAll(/SPIKE:([a-z0-9-]+)/g)].at(-1);
    if (found) { latest = index; label = found[1]; }
  });
  const later = messages.slice(latest + 1).flatMap((message) => Array.isArray(message.content) ? message.content : []);
  const uses = new Map(later.filter((part) => part.type === "tool_use").map((part) => [part.id, part]));
  const results = later.filter((part) => part.type === "tool_result" && uses.get(part.tool_use_id)?.name !== "ToolSearch");
  let step = label && tools.length ? script(label)[results.length] : undefined;
  const wanted = step?.tool ?? null;
  if (step && !tools.includes(step.tool)) {
    const query = `select:${step.tool}`;
    const asked = [...uses.values()].some((use) => use.name === "ToolSearch" && use.input?.query === query);
    step = tools.includes("ToolSearch") && !asked ? { tool: "ToolSearch", input: { query, max_results: 1 } } : undefined;
  }
  const last = results.at(-1);
  const lastText = typeof last?.content === "string" ? last.content : (last?.content ?? []).map((part) => part.text ?? "").join(" ");
  trace("model.request", { label, step: results.length, wanted, sent: step?.tool ?? null, valuesInRequest: sourcesIn(raw),
    outcome: last ? { tool: uses.get(last.tool_use_id)?.name ?? null, isError: last.is_error ?? false, text: ["EnterWorktree", "ExitWorktree"].includes(uses.get(last.tool_use_id)?.name) ? lastText.slice(0, 300) : undefined } : undefined });
  const message = { id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model, stop_sequence: null };
  if (!payload.stream) return answer(res, 200, { ...message, content: [{ type: "text", text: "Fixture complete." }], stop_reason: "end_turn", usage: { input_tokens: 10, output_tokens: 4 } });
  const sse = (event, data) => res.write(`event: ${event}\ndata: ${JSON.stringify({ type: event, ...data })}\n\n`);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse("message_start", { message: { ...message, content: [], stop_reason: null, usage: { input_tokens: 10, output_tokens: 1 } } });
  sse("content_block_start", { index: 0, content_block: step ? { type: "tool_use", id: `toolu_${records.length}`, name: step.tool, input: {} } : { type: "text", text: "" } });
  sse("content_block_delta", { index: 0, delta: step ? { type: "input_json_delta", partial_json: JSON.stringify(step.input) } : { type: "text_delta", text: "Fixture complete." } });
  sse("content_block_stop", { index: 0 });
  sse("message_delta", { delta: { stop_reason: step ? "tool_use" : "end_turn", stop_sequence: null }, usage: { output_tokens: 4 } });
  sse("message_stop", {});
  res.end();
});
base.ANTHROPIC_BASE_URL = `http://127.0.0.1:${model.address().port}`;

// Dashpot's own subscriptions go to its real publisher; `CwdChanged`, which
// it does not subscribe, is only watched.
const integration = JSON.parse(execFileSync(python, ["-c",
  "import json; from dashpot.sessions.integrate import integration; c = integration('claude-code'); print(json.dumps({'events': c.events, 'matched': c.matched_events}))"], { encoding: "utf8" }));
const handler = (...extra) => ({ type: "command", command: [process.execPath, path.join(here, "hook.mjs"), ...extra].join(" "), timeout: 30 });
const hooks = { CwdChanged: [{ hooks: [handler("--trace-only")] }] };
for (const event of integration.events) (hooks[event] ??= []).push({ hooks: [handler()] });
for (const [event, matcher] of integration.matched) (hooks[event] ??= []).push({ matcher, hooks: [handler()] });
writeFileSync(path.join(configuration, "settings.json"), JSON.stringify({ env: { ANTHROPIC_BASE_URL: base.ANTHROPIC_BASE_URL }, hooks }));
writeFileSync(path.join(configuration, ".claude.json"), JSON.stringify({
  hasCompletedOnboarding: true, theme: "dark", bypassPermissionsModeAccepted: true, customApiKeyResponses: { approved: [base.ANTHROPIC_API_KEY.slice(-20)], rejected: [] },
  projects: Object.fromEntries([main, linked, own].map((dir) => [dir, { hasTrustDialogAccepted: true, allowedTools: [] }])),
}));

// A terminal: the environment a person's shell would give what it launches.
const shell = (number, extra = {}) => ({ ...base, DASHPOT_SPIKE_LAUNCH_TOKEN: value(`launch-${number}`), ...extra });
const project = { GH_CONFIG_DIR: projectLogin };
const flags = ["--dangerously-skip-permissions", "--model", "fixture-model"];

// What the fixture's processes are, by their argument vector. Only a process
// whose environment names the fixture's configuration is ever read or
// signalled, so the person's own sessions never are.
const roleOf = (args) => args[1] === "daemon" && args[2] === "run" ? "supervisor" : args[0] === "claude bg-pty-host" ? "pty-host" : args[0] === "claude bg-spare" ? "spare"
  : /\/versions\/[^/]+$/.test(args[0]) && ["--session-id", "--resume"].includes(args[1]) ? "worker" : args.includes("--bg") ? "dispatch" : null;
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try {
    const environ = readFileSync(`/proc/${name}/environ`, "utf8");
    if (!environ.includes(`CLAUDE_CONFIG_DIR=${configuration}\0`)) return [];
    const args = readFileSync(`/proc/${name}/cmdline`, "utf8").split("\0").slice(0, -1);
    const env = Object.fromEntries(environ.split("\0").filter(Boolean).map((line) => [line.slice(0, line.indexOf("=")), line.slice(line.indexOf("=") + 1)]));
    return [{ pid: Number(name), ppid: Number(/^PPid:\s+(\d+)/m.exec(readFileSync(`/proc/${name}/status`, "utf8"))[1]), role: roleOf(args), args: shown(args), sources: sourcesIn(args.join(" ")), held: held(env) }];
  } catch { return []; }
});
const processes = (label) => trace("processes", { label, processes: fixtureProcesses().filter((entry) => entry.role) });
const supervisor = () => fixtureProcesses().find((entry) => entry.role === "supervisor") ?? null;
const alive = (pid) => existsSync(`/proc/${pid}`);

// The files the runner did not write that hold a synthetic value: the mode and
// the sources of the values. The supervisor's directory under
// `/tmp`, which the person's own supervisors share, is read by its own entry.
const daemonEntryBefore = existsSync(daemonEntry);
const modeOf = (file) => (lstatSync(file).mode & 0o7777).toString(8).padStart(4, "0");
const holding = () => {
  const found = [];
  const walk = (dir) => {
    let entries = [];
    try { entries = readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const entry of entries) {
      const file = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(file);
      else if (entry.isFile() && !written.has(file)) {
        try {
          const text = readFileSync(file, "latin1");
          if (text.includes(MARKER)) found.push({ file, mode: modeOf(file), directoryMode: modeOf(dir), sources: sourcesIn(text) });
        } catch {}
      }
    }
  };
  for (const dir of [root, runtime, daemonEntry]) walk(dir);
  return found.sort((a, b) => a.file.localeCompare(b.file));
};
// This run reads files for a value a process inherited and for one given with
// `--settings`.
const sought = (source) => source.startsWith("launch-") || source.startsWith("settings-") || source === "gh-token";
const disk = (label) => trace("disk", { label, files: holding().map((entry) => ({ ...entry, sources: entry.sources.filter(sought) })).filter((entry) => entry.sources.length) });
// What each shell snapshot exports, by name only.
const snapshots = (label) => {
  const dir = path.join(configuration, "shell-snapshots");
  const files = existsSync(dir) ? readdirSync(dir) : [];
  return trace("snapshots", { label, files: files.map((name) => ({ mode: modeOf(path.join(dir, name)), exports: [...readFileSync(path.join(dir, name), "utf8").matchAll(/^(?:export|declare -x) ([A-Za-z_][A-Za-z0-9_]*)/gm)].map((match) => match[1]) })) });
};
// What Dashpot keeps of each session's Host Process: the form of its command
// line and the sources of the values in it, never the text.
const recorded = () => [main, linked, own].flatMap((dir) => {
  const store = path.join(dir, ".dashpot", "state", "sessions");
  return (existsSync(store) ? readdirSync(store) : []).filter((name) => name.endsWith(".json")).map((name) => {
    const file = path.join(store, name);
    const { sessionId, sessionProcess } = JSON.parse(readFileSync(file, "utf8"));
    const args = sessionProcess?.arguments ?? "";
    const settings = /\s--settings(?:\s+|=)(\S)/.exec(args)?.[1];
    return { session: sessionId, mode: modeOf(file), form: /\s(--session-id|--resume|--bg-spare|-p)\s/.exec(args)?.[1] ?? null, settings: settings ? settings === "{" ? "inline" : "file" : null, sources: sourcesIn(args) };
  });
});
const dashpotRecords = (label) => trace("dashpot", { label, records: recorded() });
const dashpotEvents = () => [main, linked, own].map((dir) => path.join(dir, ".dashpot", "state", "events")).filter(existsSync)
  .flatMap((dir) => readdirSync(dir).map((name) => path.join(dir, name)));

const claude = async (args, { cwd = main, env, label, timeout = 60000 }) => {
  const child = spawn("claude", args, { cwd, env, stdio: ["ignore", "pipe", "pipe"] });
  let stdout = "";
  let stderr = "";
  child.stdout.on("data", (chunk) => { stdout += chunk; });
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  const timer = setTimeout(() => child.kill("SIGTERM"), timeout);
  const [status, signal] = await once(child, "exit");
  clearTimeout(timer);
  trace("claude", { label, args: shown(args), status, signal, stdout: args[0] === "agents" ? undefined : retained(stdout).slice(-300), stderr: status === 0 ? undefined : retained(stderr).slice(-300) });
  return stdout;
};
const reports = (label, since = 0) => records.slice(since).filter((record) => record.kind === "command" && record.label === label);
const stops = (session, since = 0) => records.slice(since).filter((record) => record.kind === "hook" && record.event === "Stop" && record.payload.session_id === session);

// A moving session reports from every place it reaches, the last one last.
const lastProbe = (label) => label.startsWith("move-") ? `${label}-managed` : label;

// The kinds of session. Each runs one labelled turn, and its sub-agent where
// the label asks for one.
const settled = async (label, since) => {
  const report = await waitFor(() => reports(lastProbe(label), since)[0], `${label} probe`, 90000);
  if (label.endsWith("-with-child")) await waitFor(() => reports(`${label}-child`, since)[0], `${label} sub-agent's probe`, 90000);
  await waitFor(() => stops(report.session, records.indexOf(report))[0], `${label} Stop`, 60000);
  return report.session;
};
const headless = async (label, { cwd = linked, env, args = [] }) => {
  const since = records.length;
  await claude(["-p", ...flags, ...args, `SPIKE:${label}`], { cwd, env, label, timeout: 120000 });
  return (await waitFor(() => reports(lastProbe(label), since)[0], `${label} probe`, 5000)).session;
};
// A client on a pseudo-terminal, typed into as a person would.
const typed = (args, { cwd, env, label }) => {
  const child = spawn("script", ["-qfec", `stty cols 120 rows 40; exec claude ${args.join(" ")}`, "/dev/null"], { cwd, env, stdio: ["pipe", "pipe", "ignore"] });
  let output = "";
  child.stdout.on("data", (chunk) => { output += chunk; });
  return { child, dump: () => { if (process.env.SPIKE_DEBUG_TERMINAL === "1") writeFileSync(path.join(root, `terminal-${label}.txt`), output); },
    enter: async (text) => { child.stdin.write(text); await delay(700); child.stdin.write("\r"); } };
};
const terminal = async (label, { cwd = linked, env }) => {
  const since = records.length;
  const client = typed(flags, { cwd, env, label });
  await waitFor(() => records.slice(since).some((record) => record.kind === "hook" && record.event === "SessionStart"), `${label} SessionStart`);
  await delay(3000);
  await client.enter(`SPIKE:${label}`);
  let session;
  try { session = await settled(label, since); } finally { client.dump(); }
  return { session, end: async () => { await client.enter("/exit"); await Promise.race([once(client.child, "exit"), delay(15000)]); client.child.kill("SIGTERM"); } };
};
const jobs = {};
const listed = async (label) => JSON.parse(await claude(["agents", "--json", "--all"], { env: shell(6), label }));
const background = async (label, { cwd = linked, env, settings }) => {
  const since = records.length;
  await claude(["--bg", "--name", label, ...flags, ...(settings ? ["--settings", settings] : []), `SPIKE:${label}`], { cwd, env, label });
  const session = await settled(label, since);
  const job = (await listed(`${label}-listed`)).find((entry) => entry.sessionId === session);
  jobs[label] = { ...job, session };
  const { pid } = job;
  const process_ = fixtureProcesses().find((entry) => entry.pid === pid);
  const host = fixtureProcesses().find((entry) => entry.pid === process_?.ppid);
  trace("worker", { label, session, pid, worker: process_, host, supervisor: supervisor()?.pid ?? null });
  return jobs[label];
};
// A turn typed into a worker through `claude attach`; the client's own
// environment is another terminal's.
const attached = async (job, label) => {
  const since = records.length;
  const client = typed(["attach", job.id], { cwd: main, env: shell(6), label });
  await delay(5000);
  try { await client.enter(`SPIKE:${label}`); await settled(label, since); } finally { client.dump(); client.child.kill("SIGTERM"); await delay(1000); }
};
// Kill a worker and wait for the process the supervisor starts in its place.
const killed = async (name, label) => {
  const job = jobs[name];
  const since = records.length;
  process.kill(job.pid, "SIGKILL");
  const started = await waitFor(() => records.slice(since).find((record) => record.kind === "hook" && record.event === "SessionStart" && record.payload.session_id === job.session), `${label} SessionStart`, 90000);
  const process_ = fixtureProcesses().find((entry) => entry.pid === started.claudePid);
  const host = fixtureProcesses().find((entry) => entry.pid === process_?.ppid);
  trace("worker", { label, session: job.session, pid: started.claudePid, worker: process_, host, supervisor: supervisor()?.pid ?? null });
  job.pid = started.claudePid;
  await delay(2000);
  await attached(job, label);
};
const spareReady = () => waitFor(() => fixtureProcesses().some((entry) => entry.role === "spare" && !Object.values(jobs).some((job) => job.pid === entry.pid)), "a pre-warmed spare", 60000);
const stopSupervisor = async (label, ...extra) => {
  const pid = supervisor()?.pid;
  await claude(["daemon", "stop", "--any", ...extra], { env: shell(6), label });
  if (pid) await waitFor(() => !alive(pid), "the supervisor's exit");
  await delay(1000);
};

// Make a stopped background session look this many days old, by the times of
// its files and by those its job states of itself.
const age = (name, days) => {
  const { id, session } = jobs[name];
  const then = new Date(Date.now() - days * 86400000);
  const state = path.join(configuration, "jobs", id, "state.json");
  const stated = JSON.parse(readFileSync(state, "utf8"));
  const keys = Object.keys(stated).filter((key) => key.endsWith("At") && stated[key]);
  for (const key of keys) stated[key] = typeof stated[key] === "number" ? then.getTime() : then.toISOString();
  writeFileSync(state, JSON.stringify(stated));
  const touch = (file) => { if (lstatSync(file).isDirectory()) for (const inner of readdirSync(file)) touch(path.join(file, inner)); utimesSync(file, then, then); };
  touch(path.join(configuration, "jobs", id));
  for (const file of transcripts(session)) touch(file);
  trace("aged", { name, days, state: stated.state ?? null, keys });
};
const transcripts = (session) => readdirSync(path.join(configuration, "projects")).map((dir) => path.join(configuration, "projects", dir, `${session}.jsonl`)).filter(existsSync);
const kept = (label, names) => trace("kept", { label, sessions: Object.fromEntries(names.map((name) => [name, { job: existsSync(path.join(configuration, "jobs", jobs[name].id)), transcript: transcripts(jobs[name].session).length > 0 }])) });

const scenarios = {
  // 1. Which commands get which source, from sessions that host themselves.
  clients: async () => {
    const env = shell(1, project);
    const session = await headless("print-with-child", { env });
    disk("print ended");
    await headless("print-resumed", { env, args: ["--resume", session] });
    await headless("print-main", { env, cwd: main });
    await headless("print-own-settings", { env, cwd: own });
    const local = path.join(main, ".claude", "settings.local.json");
    renameSync(local, `${local}.aside`);
    written.add(`${local}.aside`);
    try { await headless("print-own-settings-only", { env, cwd: own }); } finally { renameSync(`${local}.aside`, local); }
    await headless("print-settings-inline", { env, args: ["--settings", inline] });
    await headless("print-settings-file", { env, args: ["--settings", settingsFile] });
    await headless("print-own-login", { env: shell(1) });
    await headless("print-gh-token", { env: shell(1, { ...project, GH_TOKEN: value("gh-token") }) });
    const client = await terminal("terminal-with-child", { env });
    disk("terminal open");
    snapshots("terminal open");
    await client.end();
    disk("terminal ended");
    const second = await terminal("terminal-own-login", { env: shell(1) });
    await second.end();
  },
  // 2. Which hooks a change of Worktree fires.
  moves: async () => {
    const env = shell(1, project);
    await headless("move-print", { env, cwd: main });
    const client = await terminal("move-terminal", { env, cwd: main });
    await client.end();
    await background("move-background", { env, cwd: main });
    await stopSupervisor("moves over");
  },
  // 3. Background workers: a direct spawn, claimed spares and respawns, with
  // `--settings` as JSON and as a file.
  background: async () => {
    const env = shell(1, project);
    // The first dispatch starts the supervisor.
    await background("spare-inline-with-child", { env, settings: inline });
    processes("supervisor started");
    disk("first worker running");
    await spareReady();
    await background("spare-file-with-child", { env: shell(2), settings: settingsFile });
    await spareReady();
    await background("spare-plain", { env: shell(2) });
    await spareReady();
    // A dispatch that finds no usable spare spawns its worker itself. The
    // runner kills the idle spares first, which stands for one that died.
    for (const [label, settings] of [["direct-inline", inline], ["direct-file", settingsFile]]) {
      const idle = fixtureProcesses().filter((entry) => entry.role === "spare" && !Object.values(jobs).some((job) => job.pid === entry.pid));
      for (const { pid } of idle) process.kill(pid, "SIGKILL");
      trace("spares.killed", { label, count: idle.length });
      await background(label, { env: shell(2), settings });
      await spareReady();
    }
    processes("workers running");
    disk("workers running");
    await killed("spare-inline-with-child", "respawn-spare-inline");
    await killed("spare-file-with-child", "respawn-spare-file");
    await killed("direct-inline", "respawn-direct-inline");
    await killed("direct-file", "respawn-direct-file");
    disk("workers replaced");
    const job = jobs["spare-inline-with-child"];
    await claude(["stop", job.id], { env, label: "stop" });
    await delay(2000);
    disk("one worker stopped");
    const since = records.length;
    await claude(["respawn", job.id], { env, label: "respawn" });
    const started = await waitFor(() => records.slice(since).find((record) => record.kind === "hook" && record.event === "SessionStart" && record.payload.session_id === job.session), "respawned SessionStart", 60000);
    job.pid = started.claudePid;
    trace("worker", { label: "respawn-command", session: job.session, pid: job.pid, worker: fixtureProcesses().find((entry) => entry.pid === job.pid), supervisor: supervisor().pid });
    await delay(2000);
    await attached(job, "respawn-command");
    await stopSupervisor("background over");
    disk("supervisor stopped");
    dashpotRecords("supervisor stopped");
    // The person's own way to remove a job.
    for (const { id } of Object.values(jobs)) await claude(["rm", id], { env, label: "rm" });
    await delay(2000);
    disk("jobs removed");
    if (supervisor()) await stopSupervisor("removals over");
  },
  // 4. When a supervisor takes a new environment.
  refresh: async () => {
    const seen = (label) => trace("supervisor", { label, supervisor: supervisor() });
    await background("era-first", { env: shell(1, project) });
    seen("started from terminal 1");
    await spareReady();
    await background("era-later-terminal", { env: shell(2, { GH_TOKEN: value("gh-token") }) });
    seen("dispatched from terminal 2");
    await stopSupervisor("keep workers", "--keep-workers");
    trace("survivors", { alive: ["era-first", "era-later-terminal"].filter((name) => alive(jobs[name].pid)) });
    await background("era-kept-workers", { env: shell(3, { GH_TOKEN: value("gh-token") }) });
    seen("started from terminal 3");
    await attached(jobs["era-first"], "era-survivor");
    await killed("era-first", "era-survivor-replaced");
    // SIGKILL leaves the workers to the next supervisor as well.
    const { pid } = supervisor();
    process.kill(pid, "SIGKILL");
    await waitFor(() => !alive(pid), "the supervisor's exit");
    await delay(2000);
    trace("supervisor", { label: "killed", supervisor: supervisor() });
    await background("era-killed", { env: shell(4) });
    seen("started from terminal 4");
    // With every session stopped and no client, the supervisor leaves by itself.
    const last = supervisor().pid;
    for (const name of ["era-first", "era-later-terminal", "era-kept-workers", "era-killed"]) await claude(["stop", jobs[name].id], { env: shell(6), label: `stop ${name}` });
    const at = Date.now();
    let gone = false;
    try { gone = await waitFor(() => !alive(last), "the idle supervisor's exit", 180000); } catch {}
    trace("idle.exit", { gone, ms: Date.now() - at });
    await background("era-idle", { env: shell(5, project) });
    seen("started from terminal 5");
    await stopSupervisor("refresh over");
  },
  // 5. How long a background session's files stay. Claude Code sweeps old
  // files some time into a session, so a terminal is held open until its marker
  // shows that it has.
  retention: async () => {
    const env = shell(1, project);
    const names = ["kept-29-days", "kept-31-days"];
    for (const name of names) await background(name, { env, settings: inline });
    await stopSupervisor("workers stopped");
    disk("supervisor stopped");
    age(names[0], 29);
    age(names[1], 31);
    kept("aged", names);
    const marker = path.join(configuration, ".last-cleanup");
    // An earlier session may have run the day's sweep, so make one due again.
    const earlier = existsSync(marker);
    rmSync(marker, { force: true });
    const opened = Date.now();
    const client = await terminal("sweeping", { env });
    try { await waitFor(() => existsSync(marker), "the sweep", 1500000); } catch {}
    trace("sweep", { earlier, ran: existsSync(marker), ms: Date.now() - opened });
    await delay(60000);
    kept("swept", names);
    disk("swept");
    await client.end();
    for (const name of names) await claude(["rm", jobs[name].id], { env, label: "rm" });
    await delay(2000);
    kept("removed", names);
    disk("jobs removed");
    if (supervisor()) await stopSupervisor("retention over");
  },
};

const sources = ["claude-162/ancestry.mjs", ...["command.mjs", "hook.mjs", "run.mjs", "values.mjs"].map((name) => `claude-659/${name}`)].map((name) => path.join("scripts", "experiments", name));
const dashpotSources = ["src/dashpot/sessions/harnesses.py", "src/dashpot/sessions/processes.py", "src/dashpot/sessions/hook_publish.py", "src/dashpot/sessions/hook_records.py"];
const hashes = () => Object.fromEntries([...sources, ...dashpotSources].map((file) => [file, createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex")]));
const names = chosen.length ? chosen : Object.keys(scenarios);
try {
  trace("environment", { version, binarySHA256: createHash("sha256").update(readFileSync(binary)).digest("hex"), platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version,
    gh: execFileSync("gh", ["--version"], { env: base, encoding: "utf8" }).split("\n")[0], head: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    umask: "0002", lengths: LENGTHS, scenarios: names, subscriptions: integration, daemonEntryBefore, sourceSHA256: hashes() });
  for (const name of names) {
    trace("scenario", { name });
    await scenarios[name]();
    trace("scenario.end", { name });
  }
} catch (error) {
  trace("run.failed", { error: retained(String(error?.stack ?? error)).slice(0, 2000) });
  console.log(`Failed: ${retained(String(error))}`);
  process.exitCode = 1;
} finally {
  if (supervisor()) await stopSupervisor("cleanup").catch(() => {});
  await delay(3000);
  const left = fixtureProcesses();
  for (const entry of left) { try { process.kill(entry.pid, "SIGKILL"); } catch {} }
  await delay(500);
  disk("end");
  snapshots("end");
  trace("dashpot.events", { files: dashpotEvents().length, withValue: dashpotEvents().filter((file) => readFileSync(file, "utf8").includes(MARKER)).length });
  trace("stopped", { killed: left.map((entry) => entry.role), remaining: fixtureProcesses().length, daemonEntryLeft: existsSync(daemonEntry) ? readdirSync(daemonEntry).length : null, sourceSHA256: hashes() });
  for (const server of [sink, model, github]) { server.closeAllConnections(); server.close(); }
  rmSync(runtime, { recursive: true, force: true });
  console.log(`Metadata trace: ${tracePath}`);
  writeFileSync(path.join(root, "done"), "");
}
