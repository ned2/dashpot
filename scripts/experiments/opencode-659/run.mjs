// Environment run for Issue #659: which environment the commands of a session
// and of a child (Sub-agent) session get on OpenCode's shared service, whether
// they can use a login `gh` stores, and what OpenCode writes to disk of the
// variables its service and clients were started with. It drives a pinned
// OpenCode against a loopback model fixture, with its own service, state and
// configuration; nothing reaches a hosted model, or the operator's service.
//
// The service, `opencode run`, a TUI and a global plugin each have synthetic
// values of their own length, so a length says whose value a command has.
// Every record is a name, a mode, a count, a length or a time. The values
// share one marker, which the runner looks for in every file of the fixture
// and refuses to find in its own trace.
//
//   node run.mjs <absolute OpenCode 2.6.7 binary>
//   node verify.mjs <trace.jsonl>
// SPIKE_FIXTURE_PARENT names the directory the fixture is created in
// (default /var/tmp).
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, chmodSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, readlinkSync, rmSync, statSync, symlinkSync, watch, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../codex-663/ancestry.mjs";
import { alive, delay, environmentOf, onTerminal, privateTmux } from "../session-terminal-770/panes.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const host = ancestry(process.ppid, 64, 1).find((entry) => /^(claude|codex|opencode|opencode2|opencode\.exe)$/.test(entry.comm) || /\/claude\/versions\//.test(entry.cmdline));
assert(!host, `Run this outside every harness session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);
const [binary] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the OpenCode 2.6.7 binary");

const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-opencode-659-"));
console.log(`Isolated fixture: ${root}`);
const project = path.join(root, "project");
const tracePath = path.join(root, "trace.jsonl");
const GH_HOST = "opencode.fixture.invalid";

// Each value is the marker and its owner, padded to the owner's length.
const MARKER = "not-a-real-value-";
const LENGTHS = { service: 40, run: 50, tui: 60, plugin: 70, restarted: 45, defaultLogin: 51, clientLogin: 52 };
const fake = (owner) => (MARKER + owner).padEnd(LENGTHS[owner], "x");
// What a process of that owner is started with: three names all of them set,
// and one of its own, which shows a merge of two environments.
const markers = (owner) => ({ GH_TOKEN: fake(owner), DASHPOT_SPIKE_TOKEN: fake(owner), DASHPOT_SPIKE_PLAIN: fake(owner), [`DASHPOT_SPIKE_ONLY_${owner.toUpperCase()}`]: fake(owner) });
const anyValue = new RegExp(`${MARKER}[a-zA-Z]*`, "g");

const records = [];
const sessions = {};
const escaped = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const hostName = new RegExp(`\\b${escaped(os.hostname())}\\b`, "g");
const userName = new RegExp(`\\b${escaped(os.userInfo().username)}\\b`, "g");
const labelled = (text) => Object.entries(sessions).reduce((kept, [label, id]) => kept.replaceAll(id, `<${label}>`), String(text));
const retained = (text) => labelled(text).replaceAll(root, "$ROOT").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "~").replace(hostName, "<host>").replace(userName, "<user>");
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
  while (Date.now() < end) { const value = await predicate(); if (value) return value; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};

const env = {
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  XDG_RUNTIME_DIR: path.join(root, "runtime"),
  // No bus, so `gh` cannot reach a keyring.
  DBUS_SESSION_BUS_ADDRESS: `unix:path=${path.join(root, "runtime", "no-bus")}`,
  TMPDIR: path.join(root, "tmp"),
  SHELL: "/bin/bash",
  LANG: "C.UTF-8",
  GH_NO_UPDATE_NOTIFIER: "1",
  GH_TELEMETRY: "false",
  OPENCODE_DISABLE_AUTOUPDATE: "1",
  OPENCODE_DISABLE_MODELS_FETCH: "1",
  OPENCODE_DISABLE_PROJECT_CONFIG: "1",
  // Nothing but loopback is reachable.
  HTTP_PROXY: "http://127.0.0.1:9", HTTPS_PROXY: "http://127.0.0.1:9", http_proxy: "http://127.0.0.1:9", https_proxy: "http://127.0.0.1:9",
  NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost",
  PS1: "ready$ ",
};
const bin = path.join(env.HOME, ".opencode", "bin");
const configHome = path.join(env.XDG_CONFIG_HOME, "opencode");
const stateHome = path.join(env.XDG_STATE_HOME, "opencode");
for (const dir of [project, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, bin, path.join(configHome, "plugins")]) mkdirSync(dir, { recursive: true });
mkdirSync(env.XDG_RUNTIME_DIR, { mode: 0o700 });
const opencode = path.join(bin, "opencode");
copyFileSync(binary, opencode);
chmodSync(opencode, 0o755);
symlinkSync(execFileSync("sh", ["-c", "command -v tmux"], { encoding: "utf8" }).trim(), path.join(bin, "tmux"));
env.PATH = `${bin}:${path.dirname(process.execPath)}:/usr/bin:/bin`;
execFileSync("git", ["-C", project, "init", "-q", "--initial-branch=main"], { env });
const version = execFileSync(opencode, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, "opencode v2.6.7", `unexpected OpenCode version: ${version}`);

// Never synchronous: the fixture's servers answer from this process.
const run = (command, args, extra = {}, input = "") => new Promise((resolve) => {
  const child = spawn(command, args, { cwd: project, env: { ...env, ...extra }, stdio: ["pipe", "pipe", "pipe"], timeout: 120000 });
  let output = "";
  for (const stream of [child.stdout, child.stderr]) stream.on("data", (chunk) => { output += chunk; });
  child.on("error", (error) => resolve({ status: null, output: String(error) }));
  child.on("close", (status) => resolve({ status, output }));
  child.stdin.on("error", () => {});
  child.stdin.end(input);
});
const listen = async (handler, where) => {
  const server = http.createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    handler(req, res, raw);
  });
  if (where) server.listen(where); else server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return server;
};
const urlOf = (server) => `http://127.0.0.1:${server.address().port}`;

const commands = [];
const sink = await listen((req, res, raw) => { commands.push(trace("command", JSON.parse(raw))); res.end("{}"); });
// The loopback GitHub API, on a Unix socket each `gh` directory names.
const requests = [];
const githubSocket = path.join(root, "github.sock");
const github = await listen((req, res) => {
  requests.push((req.headers.authorization ?? "").replace(/^\S+ /, "").length);
  res.setHeader("content-type", "application/json");
  res.setHeader("x-oauth-scopes", "repo, read:org, gist");
  res.end(req.url.includes("graphql") ? '{"data":{"viewer":{"login":"fixture"}}}' : '{"login":"fixture"}');
}, githubSocket);

// The fixture model: `PROBE:<label>` in the latest user message that has one
// selects the plan, and each assistant message since took one step of it. A
// label with no plan runs the probe once.
const probe = (label, ...mode) => ({ name: "shell", arguments: { command: ["node", path.join(here, "command.mjs"), label, urlOf(sink), ...mode].join(" ") } });
const delegate = (child) => ({ name: "subagent", arguments: { agent: "general", description: `Fixture ${child}`, prompt: `PROBE:${child}` } });
const plans = {
  "parent-run": [probe("parent-run"), delegate("child-first")],
  "parent-tui": [probe("parent-tui"), delegate("second-first")],
  logged: [probe("logged"), delegate("logged-child")],
  print: [probe("print", "print")],
};
for (const name of ["client-only", "default", "both"]) {
  plans[`gh-${name}`] = [probe(`gh-${name}`, "gh", GH_HOST), delegate(`gh-${name}-child`)];
  plans[`gh-${name}-child`] = [probe(`gh-${name}-child`, "gh", GH_HOST)];
}
const text = (message) => typeof message.content === "string" ? message.content : JSON.stringify(message.content ?? "");
const labels = (message) => [...text(message).matchAll(/PROBE:([a-z0-9-]+)/g)].map((match) => match[1]);
const model = await listen((req, res, raw) => {
  const payload = raw ? JSON.parse(raw) : {};
  const messages = payload.messages ?? [];
  const anchor = messages.findLastIndex((message) => message.role === "user" && labels(message).length);
  const label = anchor >= 0 ? labels(messages[anchor]).at(-1) : null;
  const step = messages.slice(anchor + 1).filter((message) => message.role === "assistant").length;
  const tool = label && (payload.tools ?? []).length ? (plans[label] ?? [probe(label)])[step] : undefined;
  res.writeHead(200, { "content-type": "text/event-stream" });
  const chunk = (delta, finish = null) => res.write("data: " + JSON.stringify({ id: "fixture", object: "chat.completion.chunk", created: 1, model: "fixture", choices: [{ index: 0, delta, finish_reason: finish }] }) + "\n\n");
  if (tool) chunk({ role: "assistant", tool_calls: [{ index: 0, id: `call_${label}_${step}`, type: "function", function: { name: tool.name, arguments: JSON.stringify(tool.arguments) } }] });
  else chunk({ role: "assistant", content: "Fixture complete." });
  chunk({}, tool ? "tool_calls" : "stop");
  res.end("data: [DONE]\n\n");
});

const free = net.createServer().listen(0, "127.0.0.1");
await once(free, "listening");
const servicePort = free.address().port;
free.close();
const password = randomUUID();
writeFileSync(path.join(configHome, "service.json"), JSON.stringify({ hostname: "127.0.0.1", port: servicePort, password }));
writeFileSync(path.join(configHome, "opencode.json"), JSON.stringify({
  model: "loop/fixture", update: "disable", share: "disabled", snapshots: false, lsp: false, formatter: false,
  permissions: [{ action: "*", resource: "*", effect: "allow" }],
  providers: { loop: { name: "Loop", package: "aisdk:@ai-sdk/openai-compatible", settings: { baseURL: `${urlOf(model)}/v1`, apiKey: "fixture-unused" },
    models: { fixture: { name: "Fixture", capabilities: { tools: true, input: ["text"], output: ["text"] }, limit: { context: 128000, output: 4096 } } } } },
}));
const pluginFile = path.join(configHome, "plugins", "environment.js");
writeFileSync(pluginFile, readFileSync(path.join(here, "plugin.js"), "utf8").replace("__SPIKE_VALUE__", fake("plugin")));

const authorization = "Basic " + Buffer.from(`opencode:${password}`).toString("base64");
const api = async (method, route, data) => {
  const response = await fetch(`http://127.0.0.1:${servicePort}${route}`, { method, headers: { "content-type": "application/json", authorization }, body: data === undefined ? undefined : JSON.stringify(data), signal: AbortSignal.timeout(30000) });
  const raw = await response.text();
  assert(response.ok, `${method} ${route}: ${response.status} ${raw.slice(0, 300)}`);
  const parsed = raw ? JSON.parse(raw) : null;
  return parsed?.data ?? parsed;
};
const registration = () => { try { return JSON.parse(readFileSync(path.join(stateHome, "service.json"), "utf8")); } catch { return null; } };
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && Number(name) !== process.pid && environmentOf(Number(name)).XDG_STATE_HOME === env.XDG_STATE_HOME)
  .map((name) => { try { return describe(Number(name)); } catch { return null; } }).filter(Boolean);
// The synthetic variables a process was started with, by length.
const held = (pid) => Object.fromEntries(Object.entries(environmentOf(pid)).filter(([name]) => name === "GH_TOKEN" || name.startsWith("DASHPOT_SPIKE_")).map(([name, value]) => [name, value.length]));
const ptyDaemons = () => fixtureProcesses().filter((entry) => /opencode-pty\S* daemon/.test(entry.cmdline)).map((entry) => ({ pid: entry.pid, vars: held(entry.pid) }));

let servicePid = null;
const startService = async (label, extra) => {
  const started = await run("opencode", ["service", "start"], extra);
  await waitFor(async () => { try { return registration() && await api("GET", "/api/info"); } catch { return false; } }, `${label}: the service`);
  servicePid = registration().pid;
  // Every later request and signal reaches the fixture's own service.
  const isolated = environmentOf(servicePid).XDG_STATE_HOME === env.XDG_STATE_HOME && readlinkSync(`/proc/${servicePid}/exe`) === opencode;
  trace("service.start", { label, status: started.status, isolated, vars: held(servicePid) });
  assert(isolated, "the service is not the fixture's");
};
const stopService = async (label) => {
  const pid = servicePid;
  const stopped = await run("opencode", ["service", "stop"]);
  await waitFor(() => !alive(pid), `${label}: the service's end`);
  trace("service.stop", { label, status: stopped.status, ptyDaemons: ptyDaemons() });
};

const command = (label) => commands.find((entry) => entry.label === label);
const ran = (label) => waitFor(() => command(label), `the command ${label}`);
// A session has gone idle once OpenCode no longer lists it as active.
const idle = (label) => waitFor(async () => !JSON.stringify(await api("GET", "/api/session/active")).includes(sessions[label]), `${label} to go idle`);
const prompt = async (session, label) => {
  await api("POST", `/api/session/${sessions[session]}/prompt`, { text: `PROBE:${label}` });
  await ran(label);
  await idle(session);
  assert.equal(command(label).sessionID, sessions[session], `${label} ran in ${session}`);
};
// `opencode run`, and the names of the session and child it made.
const clientRun = async (label, child, parent, childName, extra) => {
  const ended = await run("opencode", ["run", "--title", label, `PROBE:${label}`], extra);
  sessions[parent] = (await ran(label)).sessionID;
  sessions[childName] = (await ran(child)).sessionID;
  await idle(childName);
  await idle(parent);
  const made = await api("GET", `/api/session/${sessions[childName]}`);
  trace("client.run", { label, status: ended.status, parent, child: childName, childOfParent: made.parentID === sessions[parent] });
};

// `opencode run` going on with a session that exists.
const continued = async (session, label, extra) => {
  const ended = await run("opencode", ["run", "--session", sessions[session], `PROBE:${label}`], extra);
  await ran(label);
  await idle(session);
  assert.deepEqual([ended.status, command(label).sessionID], [0, sessions[session]], `${label} went on with ${session}`);
};

// --- The disk ----------------------------------------------------------------
// The files the runner itself writes a value into.
const written = new Set([pluginFile, path.join(env.XDG_CONFIG_HOME, "gh", "hosts.yml"), path.join(root, "gh-client", "hosts.yml")]);
const modeOf = (file) => (statSync(file).mode & 0o7777).toString(8).padStart(4, "0");
const named = (file) => labelled(path.relative(root, file)).replace(/sh_[0-9a-zA-Z]+/g, "sh_<id>").replace(/prj_[0-9a-zA-Z]+|[0-9a-f]{40}/g, "<project>");
const ownersIn = (file) => {
  const found = new Set((readFileSync(file).toString("latin1").match(anyValue) ?? []).map((value) => value.slice(MARKER.length).replace(/x+$/, "")));
  return [...found].sort();
};
const holding = () => {
  const found = [];
  let searched = 0;
  let unreadable = 0;
  const walk = (dir) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const file = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(file);
      else if (entry.isFile() && file !== opencode && !written.has(file)) {
        try { const owners = ownersIn(file); searched++; if (owners.length) found.push({ file: named(file), mode: modeOf(file), directoryMode: modeOf(path.dirname(file)), owners }); } catch { unreadable++; }
      }
    }
  };
  walk(root);
  return { searched, unreadable, found: found.sort((a, b) => a.file.localeCompare(b.file)) };
};
// The rows of OpenCode's database that hold a value, read without writing to it.
const rowsHolding = () => {
  const database = new DatabaseSync(path.join(env.XDG_DATA_HOME, "opencode", "opencode.db"), { readOnly: true });
  try {
    return database.prepare("select name from sqlite_master where type = 'table'").all()
      .flatMap(({ name }) => database.prepare(`select * from "${name}"`).all())
      .filter((row) => Object.values(row).some((value) => value !== null && Buffer.from(value instanceof Uint8Array ? value : String(value)).includes(MARKER))).length;
  } finally { database.close(); }
};
// A file that comes and goes between two searches: each one that changes is
// read at once.
const passing = new Map();
let changes = 0;
const watcher = watch(root, { recursive: true }, (event, name) => {
  if (!name) return;
  const file = path.join(root, name);
  changes++;
  try { if (written.has(file) || file === opencode || !statSync(file).isFile()) return; const owners = ownersIn(file); if (owners.length) passing.set(named(file), { mode: modeOf(file), owners }); } catch {}
});
const search = async (when) => { await delay(1500); return trace("disk", { when, ...holding(), changes, passing: Object.fromEntries(passing) }); };

// --- The TUI -------------------------------------------------------------------
process.env.PATH = env.PATH;
const tmux = privateTmux(root, { ...env, ...markers("tui"), HISTFILE: "/dev/null" });
const clientOf = (name) => onTerminal(tmux.names[name].tty).find((entry) => entry.foreground && /^\S*opencode(\s|$)/.test(entry.args));
const open = async (name, session) => {
  if (!tmux.names[name]) tmux.open(name, project);
  await waitFor(() => /ready\$ *$/.test(tmux.text(name).trimEnd()), `${name}'s shell`);
  await tmux.type(name, `opencode --session ${sessions[session]}`);
  await waitFor(() => clientOf(name), `${name}'s client`);
  await waitFor(() => /PROBE:/.test(tmux.text(name)), `${name} to show ${session}`);
  await delay(3000);
  trace("tui", { step: "open", session, vars: held(clientOf(name).pid) });
};
const close = async (name) => {
  tmux.key(name, "C-c");
  await delay(500);
  if (clientOf(name)) tmux.key(name, "C-c");
  await waitFor(() => !clientOf(name), `${name}'s end`);
  // The session the client names as it exits is the one it showed last: from
  // a child's view, C-c goes to the parent first.
  await delay(500);
  trace("tui", { step: "closed", shownLast: labelled(tmux.text(name)).match(/opencode -s <(\w+)>/g)?.at(-1) ?? null });
};

const sources = ["opencode-659/run.mjs", "opencode-659/command.mjs", "opencode-659/plugin.js", "codex-663/ancestry.mjs", "session-terminal-770/panes.mjs"].map((file) => `scripts/experiments/${file}`);
const sourceHashes = () => Object.fromEntries(sources.map((file) => [file, createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex")]));
const login = async (directory, owner) => {
  mkdirSync(directory, { recursive: true, mode: 0o700 });
  writeFileSync(path.join(directory, "config.yml"), `version: "1"\nhttp_unix_socket: ${githubSocket}\n`);
  const done = await run("gh", ["auth", "login", "--with-token", "--insecure-storage", "--hostname", GH_HOST], { GH_CONFIG_DIR: directory }, fake(owner));
  trace("gh.login", { owner, status: done.status, mode: modeOf(path.join(directory, "hosts.yml")) });
};
try {
  trace("environment", { version, binarySHA256: createHash("sha256").update(readFileSync(binary)).digest("hex"), platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version,
    gh: execFileSync("gh", ["--version"], { env, encoding: "utf8" }).split("\n")[0], umask: process.umask().toString(8).padStart(4, "0"), head: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    lengths: LENGTHS, sourceSHA256: sourceHashes() });
  const paths = (await run("opencode", ["debug", "paths"])).output;
  const directories = [...paths.matchAll(/(\/\S*)/g)].map((match) => match[1]);
  trace("isolation", { directories, service: registration() });
  assert(directories.length > 3 && directories.every((name) => name.startsWith(`${root}/`)), `OpenCode would leave the fixture: ${paths}`);
  assert.equal(registration(), null);

  // Whose environment a session's and its child's commands get.
  await startService("first", markers("service"));
  await clientRun("parent-run", "child-first", "parent", "child", markers("run"));
  await prompt("child", "child-no-client");
  sessions.api = (await api("POST", "/api/session", { title: "api", location: { directory: project }, model: { id: "fixture", providerID: "loop" } })).id;
  await prompt("api", "api-only");
  await open("terminal", "child");
  await prompt("child", "child-in-tui");
  await prompt("parent", "parent-child-shown");
  await close("terminal");
  await prompt("child", "child-after-tui");
  await prompt("parent", "parent-after-tui");
  // A child made while a TUI shows its parent, and then shown by that TUI.
  await open("terminal", "parent");
  await tmux.type("terminal", "PROBE:parent-tui");
  sessions.second = (await ran("second-first")).sessionID;
  await idle("second");
  await idle("parent");
  await prompt("second", "second-parent-shown");
  // The picker lists running Sub-agents, and with C-a the finished ones.
  tmux.key("terminal", "Down");
  await delay(1000);
  tmux.key("terminal", "C-a");
  await delay(1000);
  trace("screen", { when: "picker", text: tmux.text("terminal").trimEnd().split("\n").slice(-14) });
  tmux.key("terminal", "Enter");
  await waitFor(() => /PROBE:second-parent-shown/.test(tmux.text("terminal")), "the terminal to show the second child", 15000);
  await delay(2000);
  await prompt("second", "second-shown");
  await close("terminal");
  await prompt("parent", "parent-tui-closed");
  await continued("parent", "parent-run-again", markers("run"));
  trace("processes", { when: "service running", ptyDaemons: ptyDaemons() });
  await search("after the commands");
  await stopService("first");
  await search("service stopped");

  // A service started again, with other values, logging at its lowest level.
  await startService("restarted", { ...markers("restarted"), OPENCODE_LOG_LEVEL: "DEBUG" });
  await prompt("child", "child-restarted");
  await prompt("parent", "parent-restarted");
  await continued("parent", "parent-continued", markers("run"));
  await clientRun("logged", "logged-child", "logged", "logged-child", markers("run"));
  const log = readFileSync(path.join(env.XDG_DATA_HOME, "opencode", "log", "opencode.log"), "utf8");
  trace("log", { debugLines: log.match(/level=debug/gi)?.length ?? 0 });
  await search("logging at DEBUG");
  process.kill(servicePid, "SIGKILL");
  await waitFor(() => !alive(servicePid), "the killed service");
  await search("service killed");

  // A login `gh` stores, with no token in any environment.
  await startService("no-token", {});
  await login(path.join(root, "gh-client"), "clientLogin");
  const clientDirectory = { GH_CONFIG_DIR: path.join(root, "gh-client") };
  await clientRun("gh-client-only", "gh-client-only-child", "gh-client-only", "gh-client-only-child", clientDirectory);
  await login(path.join(env.XDG_CONFIG_HOME, "gh"), "defaultLogin");
  await clientRun("gh-default", "gh-default-child", "gh-default", "gh-default-child", {});
  await clientRun("gh-both", "gh-both-child", "gh-both", "gh-both-child", clientDirectory);
  trace("gh.requests", { tokenLengths: [...new Set(requests)].sort() });
  await search("before a command prints a value");

  // The search does find a value: a command prints one, and OpenCode keeps
  // the output of a command.
  await run("opencode", ["run", "--title", "print", "PROBE:print"], markers("run"));
  sessions.print = (await ran("print")).sessionID;
  await idle("print");
  await search("a command printed a value");
  // What is left of that output once its session is deleted.
  const before = rowsHolding();
  await api("DELETE", `/api/session/${sessions.print}`);
  const gone = await fetch(`http://127.0.0.1:${servicePort}/api/session/${sessions.print}`, { headers: { authorization }, signal: AbortSignal.timeout(30000) });
  await stopService("last");
  trace("deleted", { status: gone.status, rowsBefore: before, rowsAfter: rowsHolding() });
  await search("the printing session deleted");
} catch (error) {
  trace("run.failed", { error: retained(String(error?.stack ?? error)).replaceAll(anyValue, "<synthetic>").slice(0, 2000) });
  for (const name of Object.keys(tmux.names)) trace("screen", { when: "failure", text: tmux.text(name).trimEnd().split("\n").slice(-30) });
  console.log(`Failed: ${error}`);
  process.exitCode = 1;
} finally {
  watcher.close();
  tmux.stop();
  if (registration() && alive(registration().pid)) await run("opencode", ["service", "stop"]);
  await delay(1000);
  // Only processes started with the fixture's own state directory.
  const left = fixtureProcesses();
  for (const entry of left) { try { process.kill(entry.pid, "SIGTERM"); } catch {} }
  await delay(1500);
  trace("stopped", { terminated: left.map((entry) => entry.comm), remaining: fixtureProcesses().length, sourceSHA256: sourceHashes() });
  for (const server of [model, sink, github]) { server.closeAllConnections(); server.close(); }
  // The copied release is large; the trace stays.
  rmSync(opencode, { force: true });
  console.log(`Metadata trace: ${tracePath}`);
  writeFileSync(path.join(root, "done"), "");
}
