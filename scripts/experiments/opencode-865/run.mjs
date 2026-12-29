// The Issue #865 run: whether a shell OpenCode runs can carry the identity of
// another harness's session below an `opencode-pty` daemon whose server is
// gone, and what `dashpot work start` does there. It drives a pinned OpenCode
// against a loopback model fixture, with its own service, state and
// configuration. Nothing reaches a hosted model, or the operator's service,
// configuration or credentials.
//
// No Codex runs. A process named `codex`, a copy of bash, stands in for one:
// Dashpot's own hook publishes a live Codex session from it, and it runs its
// commands with the variables Codex gives a shell, under a synthetic thread
// id. A terminal "opened from Codex" has the same variables.
//
// Two installations of Dashpot run in each shell: one built from the
// revision given, before the change, and one from this checkout.
//
//   node run.mjs <OpenCode 2.6.7 binary> <OpenCode 2.6.6 binary> <revision before the change>
//   node verify.mjs <trace.jsonl> [--strict]
// Both binaries are absolute paths. SPIKE_FIXTURE_PARENT names the directory
// the fixture is created in (default /var/tmp); keep it short, since OpenCode
// puts a Unix socket below it.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, chmodSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, readlinkSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, inFixture } from "../opencode-163/ancestry.mjs";
import { alive, delay, onTerminal, privateTmux } from "../session-terminal-770/panes.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const above = [];
for (let pid = process.ppid; pid > 1 && above.length < 64;) { try { const entry = describe(pid); above.push(entry); pid = entry.ppid; } catch { break; } }
const host = above.find((entry) => /^(claude|codex|opencode|opencode2|opencode\.exe)$/.test(entry.comm) || /\/claude\/versions\//.test(entry.cmdline));
assert(!host, `Run this outside every harness session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);
const [binary, olderBinary, revision] = process.argv.slice(2);
for (const [given, what] of [[binary, "OpenCode 2.6.7"], [olderBinary, "OpenCode 2.6.6"]]) assert(given && path.isAbsolute(given), `Pass the absolute path to the ${what} binary`);
assert(revision, "Pass the revision to build the Dashpot from before the change of");
const git = (...args) => execFileSync("git", ["-C", checkout, ...args], { encoding: "utf8", maxBuffer: 1 << 28 }).trim();
const beforeHead = git("rev-parse", "--verify", `${revision}^{commit}`);

const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dp-oc-865-"));
console.log(`Isolated fixture: ${root}`);
const project = path.join(root, "project");
const tracePath = path.join(root, "trace.jsonl");
const gates = path.join(root, "gates");
const installs = path.join(root, "installs");
const THREAD = "00000000-0000-4000-8000-000000000865";

const records = [];
const sessions = {};
const escaped = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const hostName = new RegExp(`\\b${escaped(os.hostname())}\\b`, "g");
const userName = new RegExp(`\\b${escaped(os.userInfo().username)}\\b`, "g");
const labelled = (text) => Object.entries(sessions).reduce((kept, [label, id]) => kept.replaceAll(id, `<${label}>`), String(text)).replaceAll(THREAD, "<codex thread>");
const retained = (text) => labelled(text).replaceAll(path.dirname(olderBinary), "$OLDER_BINARY_DIR").replaceAll(root, "$ROOT").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "~").replace(hostName, "<host>").replace(userName, "<user>");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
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
  TMPDIR: path.join(root, "tmp"),
  SHELL: "/bin/bash",
  LANG: "C.UTF-8",
  OPENCODE_DISABLE_AUTOUPDATE: "1",
  OPENCODE_DISABLE_MODELS_FETCH: "1",
  OPENCODE_DISABLE_PROJECT_CONFIG: "1",
  // Nothing but loopback is reachable.
  HTTP_PROXY: "http://127.0.0.1:9", HTTPS_PROXY: "http://127.0.0.1:9", http_proxy: "http://127.0.0.1:9", https_proxy: "http://127.0.0.1:9",
  NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost",
  DASHPOT_STATE_DIR: path.join(root, "dashpot-state"),
  // Ancestry walks from shells end at this runner.
  SPIKE_STOP_PID: String(process.pid),
  SPIKE_GATES: gates,
  SPIKE_INSTALLS: installs,
  PS1: "ready$ ",
};
const bin = path.join(env.HOME, ".opencode", "bin");
const olderBin = path.join(root, "older", "bin");
const tools = path.join(root, "bin");
const configHome = path.join(env.XDG_CONFIG_HOME, "opencode");
for (const dir of [project, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, bin, olderBin, tools, configHome, gates, installs]) mkdirSync(dir, { recursive: true });
const place = (source, target) => { copyFileSync(source, target); chmodSync(target, 0o755); };
place(binary, path.join(bin, "opencode"));
place(olderBinary, path.join(olderBin, "opencode"));
place("/bin/bash", path.join(tools, "codex"));
symlinkSync(execFileSync("sh", ["-c", "command -v tmux"], { encoding: "utf8" }).trim(), path.join(tools, "tmux"));
// A command with the variables Codex gives a shell; it leaves no process.
writeFileSync(path.join(tools, "from-codex"), `#!/bin/sh\nexport CODEX_THREAD_ID=${THREAD} CODEX_SESSION_ID=${THREAD}\nexec "$@"\n`, { mode: 0o755 });
const uv = execFileSync("sh", ["-c", "command -v uv"], { encoding: "utf8" }).trim();
env.PATH = `${bin}:${tools}:${path.dirname(process.execPath)}:/usr/bin:/bin`;
const versionOf = (directory) => execFileSync(path.join(directory, "opencode"), ["--version"], { env, encoding: "utf8" }).trim();
const [version, olderVersion] = [versionOf(bin), versionOf(olderBin)];
assert.deepEqual([version, olderVersion], ["opencode v2.6.7", "opencode v2.6.6"]);

// Dashpot as installed from each revision.
const source = path.join(root, "source");
mkdirSync(source);
execFileSync("sh", ["-c", `git -C "$1" archive "$2" | tar -x -C "$3"`, "sh", checkout, beforeHead, source], { stdio: "pipe" });
for (const [name, from] of [["before", source], ["after", checkout]]) {
  const dist = path.join(root, "dist", name);
  execFileSync(uv, ["build", "-q", "--wheel", "-o", dist, from], { stdio: "pipe" });
  const [wheel] = readdirSync(dist).filter((file) => file.endsWith(".whl"));
  execFileSync(uv, ["venv", "-q", "--python", path.join(checkout, ".venv", "bin", "python"), path.join(installs, name)], { stdio: "pipe" });
  execFileSync(uv, ["pip", "install", "-q", "--offline", "--python", path.join(installs, name, "bin", "python"), path.join(dist, wheel)], { stdio: "pipe" });
}

// A Dashpot Project with one Local Issue.
mkdirSync(path.join(project, ".dashpot"));
mkdirSync(path.join(project, "issues"));
writeFileSync(path.join(project, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
writeFileSync(path.join(project, "issues", "issue-1.md"), `---\n${JSON.stringify({ id: "I_1", number: 1, reference: "issue-1", state: "open", stateReason: null, labels: [], assignees: [], author: "fixture",
  relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null, createdAt: "2026-12-01T00:00:00Z", updatedAt: "2026-12-01T00:00:00Z", closedAt: null })}\n---\n# Fixture Issue\n\nBody.\n`);
for (const args of [["init", "-q", "--initial-branch=main"], ["add", "."], ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "Fixture"]]) execFileSync("git", ["-C", project, ...args], { env });

const listen = async (handler) => {
  const server = http.createServer(async (req, res) => { let raw = ""; for await (const chunk of req) raw += chunk; handler(res, raw ? JSON.parse(raw) : {}); });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return { server, url: `http://127.0.0.1:${server.address().port}` };
};
let servicePid = null;
// Whose session or process each identity variable names, never its value.
const whose = (name, value) => value === "" ? "blank" : value === THREAD ? "the codex stand-in's thread" : name === "OPENCODE" ? value
  : value === String(servicePid) ? "the running server" : Object.entries(sessions).find(([, id]) => id === value)?.[0] ?? "something else";
const commands = [];
const sink = await listen((res, body) => {
  const { variables, results, ...rest } = body;
  const fields = { ...rest };
  if (variables) fields.variables = Object.fromEntries(Object.entries(variables).map(([name, value]) => [name, whose(name, value)]));
  if (results) fields.results = Object.fromEntries(Object.entries(results).map(([name, { status, output, active }]) => [name, { status, output, active: active.map(({ harness, sessionId }) => ({ harness, session: whose("", sessionId) })) }]));
  commands.push(trace("command", fields));
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

// The fixture model: `PROBE:<label>` in the latest user message runs one
// shell command of that name, and the turn ends with its result.
const line = (label) => `node ${path.join(here, "command.mjs")} ${label}${label.endsWith("held") ? " --held" : ""}`;
const text = (message) => typeof message.content === "string" ? message.content : JSON.stringify(message.content ?? "");
const labels = (message) => [...text(message).matchAll(/PROBE:([a-z0-9-]+)/g)].map((match) => match[1]);
const model = await listen((res, payload) => {
  const messages = payload.messages ?? [];
  const anchor = messages.findLastIndex((message) => message.role === "user" && labels(message).length);
  const done = messages.slice(anchor + 1).some((message) => message.role === "assistant");
  const label = anchor >= 0 && !done && (payload.tools ?? []).length ? labels(messages[anchor]).at(-1) : null;
  const chunk = (delta, finish = null) => res.write("data: " + JSON.stringify({ id: "fixture", object: "chat.completion.chunk", created: 1, model: "fixture", choices: [{ index: 0, delta, finish_reason: finish }] }) + "\n\n");
  res.writeHead(200, { "content-type": "text/event-stream" });
  if (label) chunk({ role: "assistant", tool_calls: [{ index: 0, id: `call_${label}`, type: "function", function: { name: "shell", arguments: JSON.stringify({ command: line(label) }) } }] });
  else chunk({ role: "assistant", content: "Fixture complete." });
  chunk({}, label ? "tool_calls" : "stop");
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
  providers: { loop: { name: "Loop", package: "aisdk:@ai-sdk/openai-compatible", settings: { baseURL: `${model.url}/v1`, apiKey: "fixture-unused" },
    models: { fixture: { name: "Fixture", capabilities: { tools: true, input: ["text"], output: ["text"] }, limit: { context: 128000, output: 4096 } } } } },
}));
const authorization = "Basic " + Buffer.from(`opencode:${password}`).toString("base64");
const api = async (method, route, data) => {
  const response = await fetch(`http://127.0.0.1:${servicePort}${route}`, { method, headers: { "content-type": "application/json", authorization, "x-opencode-directory": encodeURIComponent(project) }, body: data === undefined ? undefined : JSON.stringify(data), signal: AbortSignal.timeout(30000) });
  const raw = await response.text();
  assert(response.ok, `${method} ${route}: ${response.status} ${raw.slice(0, 300)}`);
  const parsed = raw ? JSON.parse(raw) : null;
  return parsed?.data ?? parsed;
};
const registration = () => { try { return JSON.parse(readFileSync(path.join(env.XDG_STATE_HOME, "opencode", "service.json"), "utf8")); } catch { return null; } };

// Every process of the fixture, by the configuration directory in its
// environment, so no other process is ever recorded or signalled.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && Number(name) !== process.pid && inFixture(name, env.XDG_CONFIG_HOME))
  .map((name) => { try { return describe(Number(name)); } catch { return null; } }).filter(Boolean);
const daemons = () => fixtureProcesses().filter((entry) => entry.comm === "opencode-pty" && / daemon /.test(entry.cmdline))
  .map(({ pid, ppid }) => ({ pid, child: ppid === servicePid ? "of the running server" : alive(ppid) && inFixture(ppid, env.XDG_CONFIG_HOME) ? "of another fixture process" : "of a process outside the fixture" }));
// The process that runs a command which has started and not ended.
const commandProcess = (label) => {
  const found = fixtureProcesses().filter((entry) => /^\S*node /.test(entry.cmdline) && entry.cmdline.endsWith(`command.mjs ${label} --held`));
  assert.equal(found.length, 1, `one process runs ${label}`);
  return found[0].pid;
};
// The service once another process than `previous` answers for it.
const awaitService = async (label, previous) => {
  await waitFor(async () => {
    const found = registration();
    if (!found || found.pid === previous || !alive(found.pid)) return false;
    try { await api("GET", "/api/info"); return true; } catch { return false; }
  }, `${label}: the service`);
  servicePid = registration().pid;
  const executable = readlinkSync(`/proc/${servicePid}/exe`);
  assert(executable.startsWith(`${root}/`) && inFixture(servicePid, env.XDG_CONFIG_HOME), "the service is not the fixture's");
  const variables = readFileSync(`/proc/${servicePid}/environ`, "utf8").split("\0").filter((entry) => /^(CODEX_|CLAUDE|OPENCODE_SESSION_ID=|DASHPOT_AGENT)/.test(entry)).map((entry) => entry.slice(0, entry.indexOf("=")));
  return trace("service", { label, pid: servicePid, executable, identityVariables: variables.sort(), previous: previous ?? null, previousAlive: previous ? alive(previous) : null, daemons: daemons() });
};

const command = (label, phase = "end") => commands.find((entry) => entry.label === label && entry.phase === phase);
const ran = (label, phase) => waitFor(() => command(label, phase), `the command ${label}`);
const idle = async (session) => { await waitFor(async () => !JSON.stringify(await api("GET", "/api/session/active")).includes(sessions[session]), `${session} to go idle`); };
const prompt = async (session, label, phase = "end") => { await api("POST", `/api/session/${sessions[session]}/prompt`, { text: `PROBE:${label}` }); await ran(label, phase); if (phase === "end") await idle(session); };
// The route a client's `!` uses, without the client.
const shell = async (session, label, phase = "end") => { api("POST", `/api/session/${sessions[session]}/shell`, { command: line(label) }).catch(() => {}); await ran(label, phase); };
const create = async (label) => { sessions[label] = (await api("POST", "/api/session", { title: label, location: { directory: project }, model: { id: "fixture", providerID: "loop" } })).id; };

// --- Codex's stand-in ---------------------------------------------------------
const standIn = spawn(path.join(tools, "codex"), ["--noprofile", "--norc", "-c", 'while IFS= read -r line; do eval "$line"; done'], { cwd: project, env, stdio: ["pipe", "ignore", "ignore"] });
const inCodex = (commandLine) => standIn.stdin.write(`${commandLine}\n`);
const codexHook = (event) => inCodex(`printf '%s' '${JSON.stringify({ session_id: THREAD, cwd: project, ...event })}' | "$SPIKE_INSTALLS/before/bin/dashpot-codex-hook"; printf '%s' "$?" > "$SPIKE_GATES/hook-${event.hook_event_name}"`);
const gate = (name) => { try { return readFileSync(path.join(gates, name), "utf8"); } catch { return null; } };
// `opencode run`, as an agent in Codex runs it.
const runFromCodex = async (label, ...args) => {
  inCodex(`from-codex opencode run ${args.join(" ")} PROBE:${label} < /dev/null > "$SPIKE_GATES/out-${label}" 2>&1; printf '%s' "$?" > "$SPIKE_GATES/exit-${label}"`);
  await ran(label);
  trace("client.run", { label, status: Number(await waitFor(() => gate(`exit-${label}`), `${label}'s client to exit`)) });
};

// The shared service, started in Codex's shell.
const startFromCodex = async (label) => {
  inCodex(`from-codex opencode service start < /dev/null > /dev/null 2>&1; printf '%s' "$?" > "$SPIKE_GATES/started-${label}"`);
  assert.equal(await waitFor(() => gate(`started-${label}`), `${label}: opencode service start`), "0");
};

// --- Terminals ----------------------------------------------------------------
process.env.PATH = env.PATH;
const tmux = privateTmux(root, { ...env, HISTFILE: "/dev/null" });
const clientOf = (name) => onTerminal(tmux.names[name].tty).find((entry) => entry.foreground && /^\S*opencode(\s|$)/.test(entry.args));
const open = async (name, session, { from = "", directory = bin } = {}) => {
  tmux.open(name, project);
  await waitFor(() => /ready\$ *$/.test(tmux.text(name).trimEnd()), `${name}'s shell`);
  await tmux.type(name, `clear; ${from} ${path.join(directory, "opencode")} --session ${sessions[session]}`);
  await waitFor(() => clientOf(name), `${name}'s client`);
  trace("terminal", { name, session, variables: from ? "opened from Codex" : "none", executable: path.join(directory, "opencode") });
};
// Waits until the client has drawn the session; the release notes, which a
// new client shows once, are dismissed.
const drawn = async (name) => { await waitFor(() => { const shown = tmux.text(name); if (/ok enter/.test(shown)) { tmux.key(name, "Enter"); return false; } return /PROBE:|Fixture complete/.test(shown); }, `${name} to show its session`); await delay(3000); };
const typed = async (name, label) => { await tmux.type(name, `PROBE:${label}`); await ran(label); await delay(1500); };
const bang = async (name, label) => { tmux.key(name, "-l", "!"); await delay(700); await tmux.type(name, line(label)); await ran(label); await delay(1500); };
const close = async (name) => {
  for (let tries = 0; tries < 6 && clientOf(name); tries++) { tmux.key(name, "C-c"); await delay(700); }
  await waitFor(() => !clientOf(name), `${name}'s end`);
};

const sources = ["src/dashpot/sessions/session_identity.py", "src/dashpot/sessions/processes.py", "src/dashpot/sessions/harnesses.py", "src/dashpot/sessions/hook_claims.py", "src/dashpot/plugins/opencode.js",
  "scripts/experiments/opencode-865/run.mjs", "scripts/experiments/opencode-865/command.mjs", "scripts/experiments/opencode-163/ancestry.mjs", "scripts/experiments/session-terminal-770/panes.mjs"];
const sha256 = (data) => createHash("sha256").update(data).digest("hex");
const sourceHashes = () => Object.fromEntries(sources.map((file) => [file, sha256(readFileSync(path.join(checkout, file)))]));

let failure = null;
try {
  trace("environment", { version, binarySHA256: sha256(readFileSync(binary)), olderVersion, olderBinarySHA256: sha256(readFileSync(olderBinary)), tmux: tmux.tmux("-V"), node: process.version, platform: `${os.platform()} ${os.arch()}`,
    dashpotHead: git("rev-parse", "HEAD"), beforeHead, changedSinceBefore: git("diff", "--name-only", beforeHead, "--", "src").split("\n").filter(Boolean), sourceSHA256: sourceHashes() });
  const paths = execFileSync("opencode", ["debug", "paths"], { env, encoding: "utf8", timeout: 20000 });
  const directories = [...paths.matchAll(/(\/\S*)/g)].map((match) => match[1]);
  trace("isolation", { directories, service: registration() });
  assert(directories.length > 3 && directories.every((name) => name.startsWith(`${root}/`)), `OpenCode would leave the fixture: ${paths}`);
  assert.equal(registration(), null);

  // The live Codex session whose identity the shells may inherit.
  codexHook({ hook_event_name: "SessionStart", source: "startup" });
  codexHook({ hook_event_name: "UserPromptSubmit", turn_id: "turn-1", prompt: "" });
  await waitFor(() => gate("hook-UserPromptSubmit"), "Codex's hooks");
  trace("codex", { process: { pid: standIn.pid, comm: describe(standIn.pid).comm }, hooks: [gate("hook-SessionStart"), gate("hook-UserPromptSubmit")].map(Number) });

  // `opencode run` where no service runs.
  await runFromCodex("private-model");
  trace("private", { service: registration(), daemons: daemons() });

  // A service started in Codex's shell, still running.
  await startFromCodex("first");
  await awaitService("started from Codex", null);
  for (const session of ["main", "api", "held"]) await create(session);
  await runFromCodex("live-model", "--session", sessions.main);
  await prompt("api", "live-api-model");
  await shell("api", "live-api-user");
  await open("live", "main", { from: "from-codex" });
  await drawn("live");
  await bang("live", "live-user");
  await close("live");
  // Two shells that are still running when the server goes.
  await prompt("held", "model-held", "start");
  await shell("api", "user-held", "start");

  // Replaced by the TUI of another release, opened from Codex's shell.
  let previous = servicePid;
  await open("older", "main", { from: "from-codex", directory: olderBin });
  await awaitService("replaced from Codex", previous);
  for (const label of ["model-held", "user-held"]) {
    writeFileSync(path.join(gates, label), "");
    await ran(label);
  }
  await drawn("older");
  await typed("older", "replaced-model");
  await bang("older", "replaced-user");
  await prompt("api", "replaced-api-model");
  await shell("api", "replaced-api-user");
  await api("POST", "/api/pty", { command: process.execPath, args: [path.join(here, "command.mjs"), "replaced-terminal"], cwd: project });
  await ran("replaced-terminal");
  await close("older");

  // Replaced again, by a TUI that inherited nothing; and then `opencode run`
  // in Codex's shell goes on with a session there.
  previous = servicePid;
  await open("plain", "main");
  await awaitService("replaced from a plain terminal", previous);
  await drawn("plain");
  await typed("plain", "plain-model");
  await bang("plain", "plain-user");
  await prompt("api", "plain-api-model");
  await close("plain");
  await runFromCodex("plain-run-model", "--session", sessions.main);

  // Killed, and started again in Codex's shell.
  previous = servicePid;
  process.kill(previous, "SIGKILL");
  await waitFor(() => !alive(previous), "the killed service");
  await delay(1000);
  trace("killed", { pid: previous, daemons: daemons() });
  await startFromCodex("again");
  await awaitService("restarted from Codex after a kill", previous);
  await runFromCodex("killed-model", "--session", sessions.main);
  await shell("main", "killed-user");

  // Killed again: this server started its daemon itself, and a model's command
  // is running below it.
  await create("cut");
  await prompt("cut", "cut-held", "start");
  previous = servicePid;
  const cut = commandProcess("cut-held");
  trace("command.running", { label: "cut-held", alive: alive(cut), daemons: daemons() });
  process.kill(previous, "SIGKILL");
  await waitFor(() => !alive(previous), "the second killed service");
  await delay(1000);
  trace("killed", { pid: previous, daemons: daemons(), commandAlive: alive(cut) });
  writeFileSync(path.join(gates, "cut-held"), "");
  await startFromCodex("third");
  await awaitService("restarted from Codex after a second kill", previous);
  await runFromCodex("third-model", "--session", sessions.main);

  // With Dashpot's plugin, on a server started and then replaced from Codex.
  const stop = async (label) => { const pid = servicePid; execFileSync("opencode", ["service", "stop"], { env, stdio: "pipe", timeout: 60000 }); await waitFor(() => !alive(pid), `${label}: the service's end`); await delay(1000); trace("service.stop", { label, daemons: daemons() }); };
  await stop("before the plugin");
  trace("integrated", { output: execFileSync(path.join(installs, "after", "bin", "dashpot"), ["integrate", "opencode"], { cwd: project, env, encoding: "utf8", timeout: 60000 }) });
  previous = servicePid;
  await startFromCodex("plugin");
  await awaitService("started from Codex with the plugin", previous);
  await runFromCodex("plugin-live-model", "--session", sessions.main);
  previous = servicePid;
  await open("plugin", "main", { from: "from-codex", directory: olderBin });
  await awaitService("replaced from Codex with the plugin", previous);
  await drawn("plugin");
  await typed("plugin", "plugin-model");
  await bang("plugin", "plugin-user");
  await close("plugin");
  await stop("last");
} catch (error) {
  failure = error;
  trace("run.failed", { error: String(error?.stack ?? error).slice(0, 2000) });
  for (const name of Object.keys(tmux.names)) { try { trace("screen", { name, text: tmux.text(name).trimEnd().split("\n").slice(-30) }); } catch {} }
} finally {
  tmux.stop();
  standIn.stdin.end();
  standIn.kill("SIGTERM");
  if (registration() && alive(registration().pid)) { try { execFileSync("opencode", ["service", "stop"], { env, stdio: "pipe", timeout: 60000 }); } catch {} }
  await delay(1500);
  const left = fixtureProcesses();
  for (const entry of left) { try { process.kill(entry.pid, "SIGTERM"); } catch {} }
  await delay(1500);
  for (const entry of fixtureProcesses()) { try { process.kill(entry.pid, "SIGKILL"); } catch {} }
  await delay(500);
  trace("stopped", { terminated: left.map((entry) => entry.comm), remaining: fixtureProcesses().length, sourceSHA256: sourceHashes() });
  for (const { server } of [model, sink]) { server.closeAllConnections(); server.close(); }
  // The copied releases and installations are large; the trace stays.
  for (const large of [bin, olderBin, installs, source, path.join(root, "dist")]) rmSync(large, { recursive: true, force: true });
}
console.log(failure ? `FAILED: ${failure.message}` : "Run complete");
console.log(`Trace: ${tracePath}`);
process.exit(failure ? 1 : 0);
