// Terminal evidence run for Issue #770: which evidence says what terminal
// displays a conversation hosted by Codex's managed app-server daemon. It
// drives a pinned Codex CLI in panes of a private tmux server against a
// loopback Responses API fixture, isolated as the codex-717 runner isolates
// it. Nothing reaches a hosted model, the operator's Codex home, daemon,
// tmux server or credentials.
//
// At each step it records, for every pane, the evidence each candidate gives:
// tmux's `pane_title`, the client's argument vector, its open files, its
// connection to the daemon, the text log it writes and what the app-server
// answers, beside what the pane's screen is known to show, and the answers of
// the prototype locator under each of its rules for a leftover title.
//
//   node run.mjs <absolute codex binary> [expected version]
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../codex-663/ancestry.mjs";
import { connectUnixWebSocket } from "../codex-663/uds-websocket.mjs";
import { alive, delay, environmentOf, onTerminal, openFiles, privateTmux, socketsBetween } from "../session-terminal-770/panes.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const binary = process.argv[2];
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Codex binary");
const expectedVersion = process.argv[3] ?? "0.180.0";
const harnessAbove = ancestry(process.ppid, 64, 1).find((entry) => entry.comm.startsWith("codex") || entry.comm === "claude"
  || entry.comm === "opencode" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!harnessAbove, `Run this outside every harness session (for example with \`setsid -f\`): pid ${harnessAbove?.pid} is ${harnessAbove?.comm}`);

// Outside the system temporary directory, where Codex refuses its helpers.
const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-codex-770-"));
console.log(`Isolated fixture: ${root}`);
const project = path.join(root, "project");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const home = os.homedir();
const hostName = new RegExp(`\\b${os.hostname().replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "g");
const userName = new RegExp(`\\b${os.userInfo().username}\\b`, "g");
const retained = (text) => String(text).replaceAll(root, "$ROOT").replaceAll(checkout, "$CHECKOUT").replaceAll(home, "~").replace(hostName, "<host>").replace(userName, "<user>");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const sources = ["scripts/experiments/codex-770/run.mjs", "scripts/experiments/session-terminal-770/panes.mjs", "scripts/experiments/session-terminal-770/locate.py", "scripts/experiments/session-terminal-770/title-writer.sh", "scripts/experiments/codex-663/ancestry.mjs", "scripts/experiments/codex-663/uds-websocket.mjs"];
const locator = path.join(checkout, "scripts/experiments/session-terminal-770/locate.py");
const titleWriter = path.join(checkout, "scripts/experiments/session-terminal-770/title-writer.sh");
const sourceHashes = () => Object.fromEntries(sources.map((file) => [file, createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex")]));

const fixtureBin = path.join(root, "bin");
mkdirSync(fixtureBin);
symlinkSync(binary, path.join(fixtureBin, "codex"));
symlinkSync(execFileSync("sh", ["-c", "command -v tmux"], { encoding: "utf8" }).trim(), path.join(fixtureBin, "tmux"));
const env = {
  PATH: `${fixtureBin}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  TMPDIR: path.join(root, "tmp"),
  CODEX_HOME: path.join(root, "codex-home"),
  PS1: "ready$ ",
};
process.env.PATH = env.PATH;
for (const dir of [project, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, env.CODEX_HOME]) mkdirSync(dir, { recursive: true });
execFileSync("git", ["-C", project, "init", "-q", "--initial-branch=main"], { env });
const version = execFileSync("codex", ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `codex-cli ${expectedVersion}`, `unexpected Codex version: ${version}`);

// The fixture model answers every request at once, except a prompt naming
// HOLD, held until released, and ESCALATE, which asks to run a command
// outside the sandbox and so opens an approval prompt.
let release = null;
const sse = (res, event) => res.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
const model = http.createServer(async (req, res) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  if (!new URL(req.url, "http://fixture").pathname.endsWith("/responses")) { res.writeHead(404); res.end("{}"); return; }
  const payload = JSON.parse(raw);
  const input = payload.input ?? [];
  const last = input.findLastIndex((item) => item.role === "user" && /SPIKE/.test(JSON.stringify(item)));
  const prompt = last < 0 ? "" : JSON.stringify(input[last]);
  const answered = input.slice(last + 1).some((item) => /_call_output$/.test(item.type ?? ""));
  trace("model.request", { thread: payload.client_metadata?.thread_id ?? null, prompt: /SPIKE:[a-z0-9-]+/i.exec(prompt)?.[0] ?? null });
  if (/HOLD/.test(prompt)) await new Promise((resolve) => { release = resolve; });
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  const id = `resp_${records.length}`;
  const escalate = /ESCALATE/.test(prompt) && !answered && (payload.tools ?? []).find((tool) => tool.name === "exec_command");
  sse(res, { type: "response.created", response: { id } });
  sse(res, { type: "response.output_item.done", item: escalate
    ? { type: "function_call", call_id: `call_${records.length}`, name: "exec_command", arguments: JSON.stringify({ cmd: `touch ${path.join(root, "never-run")}`, sandbox_permissions: "require_escalated", justification: "Fixture approval" }) }
    : { type: "message", role: "assistant", id: `msg_${records.length}`, content: [{ type: "output_text", text: "Fixture complete." }] } });
  sse(res, { type: "response.completed", response: { id, usage: { input_tokens: 10, input_tokens_details: null, output_tokens: 4, output_tokens_details: null, total_tokens: 14 } } });
  res.end();
});
model.listen(0, "127.0.0.1");
await once(model, "listening");

const bundled = JSON.parse(execFileSync("codex", ["debug", "models", "--bundled"], { env, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }));
const base = bundled.models.find((entry) => !entry.multi_agent_version && !entry.tool_mode);
assert(base, "a bundled model without a tool set or code mode");
const catalogPath = path.join(env.CODEX_HOME, "fixture-models.json");
writeFileSync(catalogPath, JSON.stringify({ models: [{ ...base, slug: "fixture", display_name: "Fixture", prefer_websockets: false }] }));
const configPath = path.join(env.CODEX_HOME, "config.toml");
const TITLE_ITEMS = ["activity", "thread-name", "project-name", "thread-id"];
const configure = (items) => writeFileSync(configPath, `model = "fixture"
model_catalog_json = "${catalogPath}"
approval_policy = "on-request"
sandbox_mode = "workspace-write"
model_provider = "fixture"
check_for_update_on_startup = false
${items ? `\n[tui]\nterminal_title = ${JSON.stringify(items)}\n` : ""}
[features]
hooks = false
# The curated plugin marketplace sync clones a GitHub repository at startup.
plugins = false
apps = false

[analytics]
enabled = false

[model_providers.fixture]
name = "Fixture"
base_url = "http://127.0.0.1:${model.address().port}/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0

[projects."${project}"]
trust_level = "trusted"
`);
const settingsPath = path.join(env.CODEX_HOME, "app-server-daemon", "settings.json");
mkdirSync(path.dirname(settingsPath), { recursive: true });
writeFileSync(settingsPath, JSON.stringify({ updater: { autoUpdateEnabled: false } }));

const tmux = privateTmux(root, env);
const fullCommand = (pid) => { try { return readFileSync(`/proc/${pid}/cmdline`, "utf8").split("\0").filter(Boolean); } catch { return []; } };
// Every process whose environment names the fixture's CODEX_HOME.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && environmentOf(Number(name)).CODEX_HOME === env.CODEX_HOME)
  .map((name) => { try { return describe(Number(name)); } catch { return null; } }).filter(Boolean);
const daemonPid = () => fixtureProcesses().find((entry) => entry.comm.startsWith("codex") && fullCommand(entry.pid).includes("--managed-daemon"))?.pid ?? null;
const waitFor = async (predicate, label, timeout = 45000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const value = await predicate(); if (value) return value; await delay(150); }
  for (const name of Object.keys(tmux.names)) trace("screen", { name, title: tmux.title(name), text: tmux.text(name).trimEnd().slice(-2500) });
  throw new Error(`Timed out: ${label}`);
};
// The client in front, or a stopped one when there is none.
const clientsOf = (name) => onTerminal(tmux.names[name].tty).filter((entry) => /^\S*codex(\s|$)/.test(entry.args));
const clientOf = (name) => clientsOf(name).find((entry) => entry.foreground) ?? clientsOf(name)[0] ?? null;

// Which conversation each pane's screen shows, as the runner's own actions
// made it; every candidate is judged against this.
const threads = {};
const showing = {};
const labelsIn = (text) => Object.keys(threads).filter((label) => text.includes(threads[label]));
const labelled = (text) => Object.entries(threads).reduce((kept, [label, id]) => kept.replaceAll(id, `<${label}>`).replaceAll(`${id.slice(0, 29)}...`, `<${label}:29>...`), text);

const locate = (label, ...extra) => {
  const ran = spawnSync("python3", ["-I", locator, "--socket", tmux.socket, ...extra, "codex", threads[label]], { encoding: "utf8", env: tmux.env });
  const pane = ran.status === 0 ? tmux.nameOf(JSON.parse(ran.stdout).pane) : null;
  return { status: ran.status, pane, reason: ran.status === 0 ? null : ran.stderr.trim() };
};
const logRows = () => {
  const file = readdirSync(env.CODEX_HOME).find((name) => /^logs_\d+\.sqlite$/.test(name));
  if (!file) return null;
  const db = new DatabaseSync(path.join(env.CODEX_HOME, file), { readOnly: true });
  try { return db.prepare("SELECT process_uuid AS process, thread_id AS thread, COUNT(*) AS rows FROM logs GROUP BY 1, 2").all().map((row) => ({ ...row })); } finally { db.close(); }
};
const api = async () => {
  const client = await connectUnixWebSocket(realpathSync(path.join(env.CODEX_HOME, "app-server-control", "app-server-control.sock")));
  let id = 0;
  const waiting = new Map();
  client.on("message", (text) => { const message = JSON.parse(text); if (message.id !== undefined && waiting.has(message.id)) { waiting.get(message.id)(message); waiting.delete(message.id); } });
  const call = (method, params = {}) => new Promise((resolve) => { waiting.set(++id, resolve); client.send(JSON.stringify({ id, method, params })); setTimeout(() => resolve({ error: { message: "no answer" } }), 10000); });
  await call("initialize", { clientInfo: { name: "spike", title: null, version: "0" }, capabilities: { experimentalApi: true } });
  client.send(JSON.stringify({ method: "initialized" }));
  return { call, close: client.close };
};
// Every key path of an answer, so the trace keeps its shape and not its text.
const keyPaths = (value, at = "") => Array.isArray(value) ? value.flatMap((entry) => keyPaths(entry, `${at}[]`))
  : value && typeof value === "object" ? Object.entries(value).flatMap(([key, entry]) => [`${at}.${key}`, ...keyPaths(entry, `${at}.${key}`)]) : [];

const serverSays = async () => {
  const client = await api();
  try {
    const answers = [await client.call("thread/loaded/list"), await client.call("server/diagnostics")];
    for (const threadId of Object.values(threads)) answers.push(await client.call("thread/read", { threadId }));
    const pids = Object.keys(tmux.names).flatMap((name) => clientsOf(name)).map((entry) => entry.pid);
    return { asked: answers.length, answered: answers.filter((answer) => answer.result).length, keys: [...new Set(answers.flatMap((answer) => keyPaths(answer.result ?? answer.error)))],
      loaded: labelsIn(JSON.stringify(answers[0].result)), namesAClient: pids.filter((pid) => new RegExp(`\\b${pid}\\b`).test(JSON.stringify(answers))) };
  } finally { client.close(); }
};
const snapshot = async (step) => {
  const daemon = daemonPid();
  const panes = {};
  for (const [name, { id, tty }] of Object.entries(tmux.names)) {
    const client = clientOf(name);
    const files = client ? openFiles(client.pid) : [];
    const logs = files.filter((file) => file.startsWith(env.CODEX_HOME) && /\.log$/.test(file));
    panes[name] = {
      shows: showing[name] ?? null, id, tty, title: labelled(tmux.title(name)), command: tmux.command(name),
      client: client && {
        pid: client.pid, foreground: client.foreground, onTerminal: clientsOf(name).length, args: labelled(client.args),
        paneInEnvironment: environmentOf(client.pid).TMUX_PANE === id,
        daemonSockets: daemon ? socketsBetween(client.pid, daemon) : 0,
        // Under the Codex home only, and by the threads a name holds.
        codexFiles: files.filter((file) => file.startsWith(env.CODEX_HOME)).map((file) => labelled(path.relative(env.CODEX_HOME, file)).replace(/[0-9a-f]{8}-[0-9a-f-]{27}/g, "<uuid>")),
        logNames: logs.map((file) => labelsIn(readFileSync(file, "utf8"))),
      },
    };
  }
  const rows = logRows();
  const server = daemon ? await serverSays() : null;
  const clientPids = Object.values(panes).map((pane) => pane.client?.pid).filter(Boolean);
  trace("snapshot", {
    step, panes, server, daemon: daemon && { pid: daemon, terminal: onTerminal(tmux.names[Object.keys(tmux.names)[0]].tty).some((entry) => entry.pid === daemon), files: labelsIn(openFiles(daemon).join("\n")) },
    logDatabase: rows && { daemonRows: rows.filter((row) => row.process?.startsWith(`pid:${daemon}:`)).length, clientRows: rows.filter((row) => clientPids.some((pid) => row.process?.startsWith(`pid:${pid}:`))).length },
    located: Object.fromEntries(Object.keys(threads).map((label) => [label, locate(label)])),
    byWriter: Object.fromEntries(Object.keys(threads).map((label) => [label, locate(label, "--writer")])),
    titleAlone: Object.fromEntries(Object.keys(threads).map((label) => [label, locate(label, "--trust-title")])),
  });
};

const shellReady = (name) => waitFor(() => /ready\$ *$/.test(tmux.text(name).trimEnd()), `${name}'s shell`);
// Clears what an ended or stopped client left on the screen and its modes.
const clean = async (name) => {
  tmux.key(name, "C-c");
  await tmux.type(name, "stty sane; clear");
  await delay(500);
  await shellReady(name);
};
const suspend = async (name) => {
  tmux.key(name, "C-z");
  await waitFor(() => !clientOf(name)?.foreground, `${name}'s client to stop`);
  await delay(1000);
};
// The text log a client writes, and whether it is there once the client is not.
const kill = async (name, signal) => {
  const { pid } = clientOf(name);
  const logs = openFiles(pid).filter((file) => file.startsWith(env.CODEX_HOME) && /\.log$/.test(file));
  process.kill(pid, signal);
  await waitFor(() => !alive(pid) || !clientsOf(name).some((entry) => entry.pid === pid), `${name}'s end by ${signal}`);
  await delay(1000);
  const kept = logs.filter((file) => existsSync(file));
  trace("text-log", { name, signal, open: logs.length, kept: kept.length, names: kept.flatMap((file) => labelsIn(readFileSync(file, "utf8"))) });
};
const ready = (name) => waitFor(() => clientOf(name)?.foreground && /›/.test(tmux.text(name)), `${name}'s composer`);
const start = async (name, ...args) => {
  if (!tmux.names[name]) tmux.open(name, project);
  await shellReady(name);
  await tmux.type(name, ["codex", ...args].join(" "));
  await ready(name);
  await delay(1500);
};
// A composer still starting its thread, or completing a slash command, can
// drop the first Enter; it is pressed once the text shows, and again while
// it is still there.
const composer = (name) => tmux.text(name).split("\n").findLast((line) => line.startsWith("›")) ?? "";
const submit = async (name, line) => {
  const start = line.slice(0, 20);
  tmux.key(name, "-l", line);
  await waitFor(() => composer(name).includes(start), `${name}'s composer to hold ${line}`);
  for (let tries = 0; tries < 8; tries++) {
    tmux.key(name, "Enter");
    await delay(1000);
    if (!composer(name).includes(start)) return;
  }
  throw new Error(`${name} never took ${line}`);
};
// Codex also asks the model to name a new conversation, on an ephemeral
// thread; only a thread with a stored rollout is a conversation.
const stored = (thread) => readdirSync(path.join(env.CODEX_HOME, "sessions"), { recursive: true }).some((file) => String(file).includes(thread));
const prompt = async (name, label, text) => {
  const before = records.length;
  await submit(name, `SPIKE:${label} ${text}`);
  const request = await waitFor(() => records.slice(before).find((record) => record.kind === "model.request" && record.prompt === `SPIKE:${label}` && stored(record.thread)), `${label}'s model request`);
  threads[label] ??= request.thread;
  assert.equal(threads[label], request.thread, `${label} stayed on its thread`);
  showing[name] = label;
};
const settled = () => delay(2500);

let failure = null;
try {
  trace("environment", { version, binarySHA256: createHash("sha256").update(readFileSync(binary)).digest("hex"), tmux: tmux.tmux("-V"), node: process.version, platform: `${os.platform()} ${os.arch()}`, titleItems: TITLE_ITEMS, sourceSHA256: sourceHashes() });

  // The hook that records which client wrote an id, on the private server.
  tmux.open("dashboard", project);
  execFileSync("sh", [titleWriter, "install", tmux.socket], { env: tmux.env });

  // The release's own title, in each situation, then the setting, with the
  // daemon left running.
  configure(null);
  await start("default");
  await prompt("default", "zero", "say so");
  await settled();
  await snapshot("default-title");
  await start("plain");
  await prompt("plain", "other", "say so");
  await settled();
  await snapshot("default-title-two");
  await submit("plain", `/resume ${threads.zero}`);
  showing.plain = "zero";
  await settled();
  await snapshot("default-title-switched-to-the-same");
  await submit("plain", "/exit");
  await waitFor(() => !clientOf("plain"), "plain's exit");
  showing.plain = null;
  await delay(1000);
  await snapshot("default-title-closed");
  const firstDaemon = daemonPid();
  configure(TITLE_ITEMS);
  await delay(3000);
  await snapshot("setting-added-while-running");

  // One terminal.
  await start("one");
  await snapshot("before-first-prompt");
  await prompt("one", "alpha", "say so");
  await settled();
  await snapshot("one-terminal");

  // While it works, and while it waits for an approval.
  await prompt("one", "alpha", "HOLD");
  await delay(1500);
  await snapshot("working");
  release();
  await settled();
  await prompt("one", "alpha", "ESCALATE");
  await waitFor(() => /Would you like|Yes, proceed|approve/i.test(tmux.text("one")), "the approval prompt");
  await delay(1000);
  await snapshot("approval-prompt");
  tmux.key("one", "Escape");
  await settled();

  // Two terminals on different conversations.
  await start("two");
  await prompt("two", "beta", "say so");
  await settled();
  await snapshot("two-terminals");

  // A conversation renamed to look like another's id.
  await submit("two", `/rename x | ${threads.alpha.slice(0, 29)}...`);
  await settled();
  await snapshot("name-imitates-an-id");
  await submit("two", "/rename beta");
  await settled();

  // Two terminals on the same conversation, which the daemon hosts for both.
  await start("three", "resume", threads.alpha);
  showing.three = "alpha";
  await settled();
  await snapshot("same-conversation-twice");

  // A terminal that switches conversation, to a new one and to a stored one.
  await submit("three", "/new");
  await waitFor(() => /Use current Git worktree/.test(tmux.text("three")), "the question where the new conversation runs");
  tmux.key("three", "Enter");
  await delay(3000);
  showing.three = null;
  await snapshot("new-before-first-prompt");
  await prompt("three", "gamma", "say so");
  await settled();
  await snapshot("switched-to-new");
  await submit("three", `/resume ${threads.beta}`);
  showing.three = "beta";
  await settled();
  await delay(1500);
  await snapshot("switched-by-resume");
  await submit("three", `/resume ${threads.gamma}`);
  showing.three = "gamma";
  await settled();
  await delay(1500);

  // The prototype shows a conversation's pane to a person's own tmux client.
  const person = await tmux.attach("dashboard");
  for (const label of ["alpha", "beta", "gamma"]) {
    const before = tmux.nameOf(tmux.clientPane(person.name));
    const located = locate(label, "--client", person.name);
    trace("switch", { label, before, located, after: tmux.nameOf(tmux.clientPane(person.name)) });
    tmux.tmux("switch-client", "-c", person.name, "-t", "=dashboard:");
  }
  person.child.kill("SIGTERM");

  // The agents overview, a view of the same client that is no conversation.
  tmux.key("two", "Left");
  await delay(2500);
  assert.match(tmux.text("two"), /Agent command center/);
  showing.two = null;
  await snapshot("agents-overview");
  tmux.key("two", "Up");
  await delay(500);
  tmux.key("two", "Enter");
  await settled();
  showing.two = "gamma";
  assert.match(tmux.text("two"), /SPIKE:gamma say so/);
  await snapshot("opened-from-overview");
  await submit("two", `/resume ${threads.beta}`);
  showing.two = "beta";
  await settled();

  // Codex stopped with job control: the title stays, the shell is in front.
  tmux.key("two", "C-z");
  await delay(1500);
  await snapshot("suspended");
  await tmux.type("two", "fg");
  await settled();
  await snapshot("resumed-to-foreground");

  // Terminals that have closed: a normal exit, then a killed client.
  await submit("three", "/exit");
  await waitFor(() => !clientOf("three"), "three's exit");
  showing.three = null;
  await delay(1000);
  await snapshot("exited");
  await kill("one", "SIGKILL");
  showing.one = null;
  await snapshot("killed");
  // The next client in that terminal: in the picker, and once it has picked.
  await clean("one");
  await tmux.type("one", "codex resume");
  await waitFor(() => clientOf("one"), "the resume picker's client");
  await delay(4000);
  assert.match(tmux.text("one"), /Resume a previous session/);
  await snapshot("picker-after-kill");
  tmux.key("one", "-l", "gamma");
  await delay(2000);
  tmux.key("one", "Enter");
  await waitFor(() => /SPIKE:gamma say so/.test(tmux.text("one")) && composer("one"), "the picked conversation");
  await settled();
  showing.one = "gamma";
  await snapshot("picked-after-kill");
  await kill("one", "SIGKILL");
  showing.one = null;
  await clean("one");
  await start("one");
  await snapshot("restarted-after-kill");
  // Ended by a signal it can handle, as a closing session sends.
  await kill("one", "SIGTERM");
  await snapshot("terminated");
  await clean("one");
  await start("one");
  // A leftover title above a live client: the first is killed, and the next
  // one is told to write no title at all, for as long as it runs.
  await prompt("one", "delta", "say so");
  await settled();
  await kill("one", "SIGKILL");
  showing.one = null;
  await clean("one");
  configure([]);
  await start("one");
  await snapshot("restarted-without-a-title");
  await prompt("one", "untitled", "say so");
  await settled();
  await snapshot("untitled-conversation");
  await submit("one", "/exit");
  await waitFor(() => !clientOf("one"), "one's exit");
  showing.one = null;
  await delay(1000);
  await snapshot("untitled-exited");
  configure(TITLE_ITEMS);

  // Two clients on one terminal: the first is stopped, a second one starts a
  // conversation there and is stopped or killed, and the first comes back.
  await start("shared");
  await prompt("shared", "first", "say so");
  await settled();
  await snapshot("first-client");
  await suspend("shared");
  await clean("shared");
  await start("shared");
  await prompt("shared", "second", "say so");
  await settled();
  await snapshot("second-client");
  await suspend("shared");
  await clean("shared");
  await tmux.type("shared", "fg %1");
  await ready("shared");
  await settled();
  showing.shared = "first";
  await snapshot("second-suspended-first-back");
  await suspend("shared");
  await clean("shared");
  await tmux.type("shared", "fg %2");
  await ready("shared");
  await settled();
  showing.shared = "second";
  await snapshot("second-back");
  await kill("shared", "SIGKILL");
  await clean("shared");
  await tmux.type("shared", "fg %1");
  await ready("shared");
  await settled();
  showing.shared = "first";
  assert.match(tmux.text("shared"), /›/);
  await snapshot("second-killed-first-back");
  await delay(20000);
  await snapshot("second-killed-first-idle");
  // The first writes its own title again once anything in it changes.
  await prompt("shared", "first", "again");
  await settled();
  await snapshot("second-killed-first-prompted");

  // The setting, turned on inside a running client.
  await submit("default", `/title ${TITLE_ITEMS.join(" ")}`);
  await settled();
  await snapshot("title-command");
  // A closed pane.
  tmux.tmux("kill-pane", "-t", tmux.names.two.id);
  delete tmux.names.two;
  await delay(1500);
  await snapshot("pane-closed");
  trace("daemon.same", { same: daemonPid() === firstDaemon });
} catch (error) {
  failure = error;
  trace("run.failed", { error: String(error?.stack ?? error).slice(0, 2000) });
} finally {
  tmux.stop();
  await delay(500);
  const stopped = spawnSync("codex", ["app-server", "daemon", "stop"], { env, encoding: "utf8", timeout: 30000 });
  await delay(1000);
  // Only processes started with the fixture's own CODEX_HOME.
  const left = fixtureProcesses();
  for (const entry of left) { try { process.kill(entry.pid, "SIGTERM"); } catch {} }
  await delay(1000);
  trace("stopped", { daemonStop: stopped.status, terminated: left.map((entry) => entry.comm), remaining: left.filter((entry) => alive(entry.pid)).length, sourceSHA256: sourceHashes() });
  model.closeAllConnections();
  model.close();
}
console.log(failure ? `FAILED: ${failure.message}` : "Run complete");
console.log(`Trace: ${tracePath}`);
process.exit(failure ? 1 : 0);
