// Same-Worktree resume run for Issues #717 and #753: what Dashpot does with
// the Agent Run of a daemon-hosted Codex session whose client exits, whose thread the
// managed daemon unloads, and which then resumes. It drives a pinned Codex
// CLI against a loopback Responses API fixture, isolated as the codex-663
// runner isolates it, with Dashpot's real Codex hook publisher.
//
// One run compares two Dashpot installs on the same Codex daemon: `base`,
// built from the commit the Issue was reproduced at, and `head`, this
// checkout. Each scenario names the install its hooks and commands use:
//
// - `retry-*`: the Issue's sequence. The skill's resume command, with launch
//   options, starts as soon as the client exits and is retried with `r`
//   until the daemon lets the thread go, so it resumes in its own client;
// - `client-*`: that command started once the thread has closed;
// - `daemon-*`: `codex resume` with no launch option once the thread has
//   closed, which the daemon hosts, then a second unload;
// - `elsewhere-head`: the same resume at another Worktree, undeclared;
// - `late-head`: the `client` resume after the settler has decided;
// - `park-head`: the `daemon` resume after the settler has decided;
// - `idle-head`: the `client` resume, with no prompt until the settler decided;
// - `quit-head`: `client`, whose client exits again inside the window, then
//   the `daemon` resume once more;
// - `outlive-head`: `client`, whose daemon is stopped inside the window;
// - `stop-head`: `daemon`, whose daemon is stopped inside the window;
// - `attach-*`: `daemon`, but started as soon as the client exits, while the
//   daemon still holds the idle thread.
//
// The `late`, `park` and `idle` sessions then run `work start`, as the
// Ended-Run Notice their hook gives them says (ADR 0176). Each model request
// records the notices its input carries.
//
//   node run.mjs <absolute codex binary> <base dashpot bin dir> <base commit> [expected version]
//   node verify.mjs <trace.jsonl> [--strict]
// SPIKE_SCENARIOS=<comma-separated names> runs a subset; SPIKE_FIXTURE_PARENT
// names the directory the fixture is created in (default /var/tmp).
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../codex-663/ancestry.mjs";
import { connectUnixWebSocket } from "../codex-663/uds-websocket.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const helpers = path.resolve(here, "..", "codex-663");
const checkout = path.resolve(here, "..", "..", "..");
const binary = process.argv[2];
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Codex binary");
const expectedVersion = process.argv[5] ?? "0.180.0";
const selected = process.env.SPIKE_SCENARIOS ? new Set(process.env.SPIKE_SCENARIOS.split(",")) : null;
// Dashpot attributes a fixture process it does not recognise to the first
// harness process above it, so the runner refuses to start below one.
const harnessAbove = ancestry(process.ppid, 64, 1).find((entry) => entry.comm.startsWith("codex") || entry.comm === "claude"
  || entry.comm === "opencode" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!harnessAbove, `Run this outside every harness session (for example with \`setsid -f\`): pid ${harnessAbove?.pid} is ${harnessAbove?.comm}`);
// The two Dashpot installs. The base one runs from its own checkout
// of the base commit, whose modules the trace hashes.
const installs = { base: path.resolve(process.argv[3] ?? ""), head: path.join(checkout, ".venv", "bin") };
const baseCommit = process.argv[4] ?? "";
assert.match(baseCommit, /^[0-9a-f]{40}$/, "Pass the base commit's full SHA");
for (const bin of Object.values(installs)) assert(existsSync(path.join(bin, "dashpot")) && existsSync(path.join(bin, "dashpot-codex-hook")), `Dashpot's commands are installed in ${bin}`);
let install = "head";
const dashpotCommand = () => path.join(installs[install], "dashpot");

// Outside the system temporary directory, which `workspace-write` makes
// writable, so the fixture is sandboxed as a checkout in a home directory is.
const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-codex-717-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const worktreeRoot = path.join(root, "repository.worktrees");
const issueA = path.join(worktreeRoot, "issue-a");
const issueB = path.join(worktreeRoot, "issue-b");
const gitDir = path.join(fixture, ".git");
const outside = path.join(root, "outside");
const worktrees = { main: fixture, "issue-a": issueA, "issue-b": issueB };
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// The operator's home directory, host name and the fixture's root never
// enter the trace.
const home = os.homedir();
const hostName = new RegExp(`\\b${os.hostname().replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "g");
const retained = (text) => String(text).replaceAll(root, "$ROOT").replaceAll(installs.base, "$BASE").replaceAll(here, "$EXPERIMENT").replaceAll(checkout, "$CHECKOUT").replaceAll(home, "~").replace(hostName, "<host>");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  const kept = record.ancestry ? { ...record, ancestry: record.ancestry.slice(0, 5) } : record;
  appendFileSync(tracePath, retained(JSON.stringify(kept)) + "\n");
  return record;
};

// The pinned release runs through a fixture-local `codex` on PATH.
const fixtureBin = path.join(root, "bin");
mkdirSync(fixtureBin);
symlinkSync(binary, path.join(fixtureBin, "codex"));
// Codex keeps one hook command for the whole run; it reaches whichever
// install the scenario selected.
const selectedInstall = path.join(root, "dashpot-install");
const publisher = path.join(fixtureBin, "publisher");
writeFileSync(publisher, `#!/bin/sh\nexec "$(cat '${selectedInstall}')/dashpot-codex-hook"\n`, { mode: 0o755 });
const useInstall = (name) => { install = name; writeFileSync(selectedInstall, installs[name]); };
useInstall("head");
const env = {
  PATH: `${fixtureBin}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  // Dashpot's machine-local state, like Codex's, stays inside the fixture.
  XDG_STATE_HOME: path.join(root, "state"),
  TMPDIR: path.join(root, "tmp"),
  CODEX_HOME: path.join(root, "codex-home"),
  TERM: "dumb",
  SPIKE_PUBLISHER: publisher,
  // Ancestry walks from hooks end at this runner.
  SPIKE_STOP_PID: String(process.pid),
};
for (const dir of [fixture, outside, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME,
  env.XDG_STATE_HOME, env.TMPDIR, env.CODEX_HOME]) mkdirSync(dir, { recursive: true });
const version = execFileSync("codex", ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `codex-cli ${expectedVersion}`, `unexpected Codex version: ${version}`);

// The disposable Dashpot Project: the main Worktree and two linked Issue
// Worktrees, with one Markdown Issue for each scenario.
const issueNumbers = Array.from({ length: 16 }, (_, index) => index + 1);
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
mkdirSync(path.join(fixture, "issues"));
for (const number of issueNumbers) {
  const metadata = { id: `I_fixture_${number}`, number, reference: `fixture-${number}`, state: "open", stateReason: null, labels: [], assignees: [], author: null,
    relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null,
    createdAt: "2026-01-01T00:00:00Z", updatedAt: "2026-01-01T00:00:00Z", closedAt: null };
  writeFileSync(path.join(fixture, "issues", `${number}.md`), `---\n${JSON.stringify(metadata, null, 2)}\n---\n# Fixture Issue ${number}\n\nDisposable.\n`);
}
const run = (command, args, { cwd = fixture, timeout = 60000 } = {}) => new Promise((resolve) => {
  const child = spawn(command, args, { cwd, env, stdio: ["ignore", "pipe", "pipe"] });
  let stdout = "";
  let stderr = "";
  child.stdout.on("data", (chunk) => { stdout += chunk; });
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  const timer = setTimeout(() => child.kill("SIGTERM"), timeout);
  child.on("exit", (status, signal) => { clearTimeout(timer); resolve({ status, signal, stdout, stderr }); });
});
const dashpotSync = (args, cwd = fixture) => {
  const ran = spawnSync(dashpotCommand(), args, { cwd, env, encoding: "utf8", timeout: 60000 });
  return { status: ran.status, stdout: ran.stdout ?? "", stderr: ran.stderr ?? "" };
};
const initialized = dashpotSync(["init", "--markdown", "issues"]);
assert.equal(initialized.status, 0, `dashpot init: ${initialized.stderr}`);
writeFileSync(path.join(fixture, ".git", "info", "exclude"), "/.dashpot/state/\n");
git("add", "-A");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");
git("worktree", "add", "-b", "issue-a", issueA);
git("worktree", "add", "-b", "issue-b", issueB);
for (const worktree of Object.values(worktrees)) mkdirSync(path.join(worktree, ".dashpot", "state"), { recursive: true });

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
  return { server, url: `http://127.0.0.1:${server.address().port}`, port: server.address().port };
};
const body = async (req) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  return raw ? JSON.parse(raw) : {};
};
const sink = await listen(async (req, res) => {
  trace("hook", await body(req));
  res.end("{}");
});
env.SPIKE_SINK = sink.url;
const stripAnsi = (text) => text.replace(/\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)/g, "").replace(/\u001b\[[0-9;?<=>]*[ -\/]*[@-~]/g, "").replace(/\u001b[()][0-9A-Za-z]|\u001b[=>78]/g, "");
const parseJson = (text) => { try { return JSON.parse(text); } catch { return null; } };

// The fixture model. The latest input item that is not a tool call and
// carries `SPIKE:<label>` selects the plan `plans[label]`; the number of tool
// outputs after it selects the step. Each step runs command.mjs, with the
// `dashpot work` command the step names. When the plan runs out, the model
// answers `DONE:<label>`. Each request records its thread, its label and step,
// and the probe report it received.
const commandScript = path.join(helpers, "command.mjs");
const plans = {};
const plan = (label, steps) => { plans[label] = steps; };
const markerPattern = /SPIKE:([a-z0-9_-]+)/g;
const isCall = (item) => /(_call|_call_output)$/.test(item.type ?? "");
const isCallOutput = (item) => /_call_output$/.test(item.type ?? "");
const probeOf = (output) => {
  const line = String(output ?? "").split("\n").find((entry) => entry.startsWith("PROBE "));
  return line ? parseJson(line.slice("PROBE ".length)) : null;
};
const writeTargets = (name) => [...Object.values(worktrees).map((worktree) => path.join(worktree, ".dashpot", "state", `probe-${name}`)), path.join(outside, `probe-${name}`)];
const modelRequests = [];
const sse = (res, event) => res.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
let modelPort = null;
const model = await listen(async (req, res) => {
  const url = new URL(req.url, "http://fixture");
  const payload = await body(req);
  if (!url.pathname.endsWith("/responses")) {
    trace("model.other", { path: url.pathname, method: req.method });
    res.writeHead(404, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: { type: "not_found", message: "fixture" } }));
    return;
  }
  const thread = payload.client_metadata?.thread_id ?? req.headers["thread_id"] ?? null;
  const input = payload.input ?? [];
  let directiveAt = -1;
  let label = null;
  input.forEach((item, index) => {
    if (isCall(item)) return;
    const found = [...JSON.stringify(item).matchAll(markerPattern)].map((match) => match[1]);
    if (found.length) { directiveAt = index; label = found.at(-1); }
  });
  const tools = (payload.tools ?? []).flatMap((tool) => tool.type === "namespace" ? (tool.tools ?? []).map((nested) => [tool.name, nested.name ?? nested.type]) : [[null, tool.name ?? tool.type]]);
  const offered = (name) => tools.find(([, toolName]) => toolName === name) ?? null;
  const outputs = input.slice(directiveAt + 1).filter(isCallOutput);
  const steps = label ? plans[label] ?? [] : [];
  const step = steps[outputs.length] ?? null;
  let item = null;
  if (step) {
    const tool = offered("exec_command");
    const name = `${label}.${outputs.length}`;
    item = tool && { type: "function_call", call_id: `call_${label}_${outputs.length}_${modelRequests.length}`, ...(tool[0] ? { namespace: tool[0] } : {}), name: "exec_command",
      arguments: JSON.stringify({ cmd: `node ${commandScript} ${name} ${dashpotCommand()} ${step.work ?? "-"} ${modelPort} ${writeTargets(name).join(" ")}`, login: false, yield_time_ms: 120000 }) };
  }
  const latestOutput = input.slice(directiveAt + 1).findLast(isCallOutput);
  // Dashpot's Ended-Run Notices, wherever Codex put them; `turn` says whether
  // one came with the label's own turn rather than an earlier one.
  const turnFrom = input.slice(0, Math.max(directiveAt, 0)).findLastIndex((entry) => entry.role === "assistant");
  const notices = input.flatMap((entry, index) => (Array.isArray(entry.content) ? entry.content : [])
    .filter((part) => part.text?.startsWith("Dashpot: this Agent Session holds no Issue work now."))
    .map((part) => ({ role: entry.role ?? null, turn: index > turnFrom, text: retained(part.text) })));
  const request = trace("model.request", { thread, label, step: outputs.length, action: item ? "exec_command" : null, missing: Boolean(step && !item), notices,
    probe: latestOutput ? probeOf(latestOutput.output) : null });
  modelRequests.push(request);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  const responseId = `resp_${records.length}`;
  sse(res, { type: "response.created", response: { id: responseId } });
  sse(res, { type: "response.output_item.done", item: item ?? { type: "message", role: "assistant", id: `msg_${records.length}`, content: [{ type: "output_text", text: label ? `DONE:${label}` : "Fixture complete." }] } });
  sse(res, { type: "response.completed", response: { id: responseId, usage: { input_tokens: 10, input_tokens_details: null, output_tokens: 4, output_tokens_details: null, total_tokens: 14 } } });
  res.end();
});
modelPort = model.port;

// The hook events `dashpot integrate codex` subscribes, each routed through
// the metadata wrapper to Dashpot's real publisher: the lifecycle events
// without a matcher, and each matched group with its own (#709).
const dashpotHooks = JSON.parse(readFileSync(path.join(checkout, "examples", "codex-hooks.json"), "utf8")).hooks;
const hookEvents = Object.keys(dashpotHooks).filter((event) => dashpotHooks[event].every((group) => !group.matcher));
const matchedHooks = Object.entries(dashpotHooks).flatMap(([event, groups]) => groups.filter((group) => group.matcher).map((group) => [event, group.matcher]));
const hookCommand = `${process.execPath} ${path.join(helpers, "hook.mjs")}`;
writeFileSync(path.join(env.CODEX_HOME, "hooks.json"), JSON.stringify({
  hooks: Object.fromEntries([...hookEvents.map((event) => [event, [{ hooks: [{ type: "command", command: hookCommand, timeout: 15 }] }]]),
    ...matchedHooks.map(([event, matcher]) => [event, [{ matcher, hooks: [{ type: "command", command: hookCommand, timeout: 15 }] }]])]),
}, null, 2));

// The model catalog names `fixture` only, a copy of a bundled entry without a
// tool set or code mode.
const bundled = JSON.parse(execFileSync("codex", ["debug", "models", "--bundled"], { env, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }));
const base = bundled.models.find((entry) => !entry.multi_agent_version && !entry.tool_mode);
assert(base, "a bundled model without a tool set or code mode");
const catalogPath = path.join(env.CODEX_HOME, "fixture-models.json");
writeFileSync(catalogPath, JSON.stringify({ models: [{ ...base, slug: "fixture", display_name: "Fixture", prefer_websockets: false }] }, null, 2));

// Codex's default for a trusted project, `workspace-write` with the network
// off, no approval ever asked (`never`), every checkout trusted.
const configPath = path.join(env.CODEX_HOME, "config.toml");
writeFileSync(configPath, `model = "fixture"
model_catalog_json = "${catalogPath}"
approval_policy = "never"
sandbox_mode = "workspace-write"
model_provider = "fixture"
check_for_update_on_startup = false

[features]
hooks = true
# The curated plugin marketplace sync clones a GitHub repository at startup.
plugins = false
apps = false

[analytics]
enabled = false

[model_providers.fixture]
name = "Fixture"
base_url = "${model.url}/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
${Object.values(worktrees).map((dir) => `\n[projects."${dir}"]\ntrust_level = "trusted"\n`).join("")}`);
// The fixture daemon's updater stays off: it would fetch the standalone
// installer over the network, and installing a release could replace or
// restart the pinned daemon mid-run.
const daemonSettingsPath = path.join(env.CODEX_HOME, "app-server-daemon", "settings.json");
mkdirSync(path.dirname(daemonSettingsPath), { recursive: true });
writeFileSync(daemonSettingsPath, JSON.stringify({ updater: { autoUpdateEnabled: false } }));
// The shared per-user daemon directory, which the operator's own Codex
// sessions use too: the run only counts its entries and never removes any.
const sharedDaemonDir = `/tmp/codex-daemon-${os.userInfo().uid}`;
const sharedEntries = () => { try { return readdirSync(sharedDaemonDir).sort(); } catch { return []; } };
const sharedBefore = sharedEntries();
// The entry this fixture's daemon binds there; other users' daemons, the
// operator's or a concurrent experiment's, add and remove entries of their own.
const ownSharedEntries = new Set();

// Every process whose environment names the fixture CODEX_HOME.
const codexProcesses = () => {
  const found = [];
  for (const name of readdirSync("/proc")) {
    if (!/^\d+$/.test(name) || Number(name) === process.pid) continue;
    let environ = "";
    try { environ = readFileSync(`/proc/${name}/environ`, "utf8"); } catch { continue; }
    if (!environ.includes(`CODEX_HOME=${env.CODEX_HOME}`)) continue;
    try { found.push(describe(Number(name))); } catch {}
  }
  return found;
};
// The daemon runs from its own copy of the release under CODEX_HOME, whose
// long path pushes its flags past the ancestry record's short command line.
const fullCommand = (pid) => { try { return readFileSync(`/proc/${pid}/cmdline`, "utf8").split("\0").join(" "); } catch { return ""; } };
const isDaemon = (entry) => entry.comm.startsWith("codex") && / app-server /.test(fullCommand(entry.pid)) && / --managed-daemon/.test(fullCommand(entry.pid));
const daemonPids = new Set();
const daemonPid = () => { const pid = codexProcesses().find(isDaemon)?.pid ?? null; if (pid) daemonPids.add(pid); return pid; };
const socketPath = path.join(env.CODEX_HOME, "app-server-control", "app-server-control.sock");
const hooks = () => records.filter((record) => record.kind === "hook");
const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (predicate()) return; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};
const settle = async (predicate, label, timeout) => {
  try { await waitFor(predicate, label, timeout); trace("wait", { label, met: true }); return true; } catch { trace("wait", { label, met: false, timeout }); return false; }
};
const mark = () => records.length;
const hookSince = (since, predicate) => hooks().find((record) => record.receipt > since && predicate(record));
const sessionEnd = (since, session) => hookSince(since, (record) => record.event === "SessionEnd" && record.payload.session_id === session);
const hookTimeline = (session) => hooks().filter((record) => record.payload.session_id === session)
  .map((record) => ({ receipt: record.receipt, at: record.receiptTime, event: record.event, source: record.payload.source ?? null, reason: record.payload.reason ?? null,
    cwd: retained(record.payload.cwd ?? ""), host: record.ancestry?.[0] ? { pid: record.ancestry[0].pid, comm: record.ancestry[0].comm, daemon: daemonPids.has(record.ancestry[0].pid) } : null,
    publisher: record.publisher.status, publisherOut: retained(record.publisher.stdout ?? "").slice(0, 300), publisherErr: retained(record.publisher.stderr ?? "").slice(0, 300) }));

// What Dashpot reports: its published view's Agent Runs and Diagnostics, and
// each Worktree's Event Log of hook outcomes and Work Store changes for the
// sessions named.
const view = async (scenario, label) => {
  const ran = await run(dashpotCommand(), ["--compact-json"]);
  const parsed = parseJson(ran.stdout);
  return trace("dashpot.view", { scenario, label, install, status: ran.status, stderr: retained(ran.stderr).slice(0, 400),
    agentRuns: parseJson(retained(JSON.stringify(parsed?.agentRuns ?? null))),
    diagnostics: (parsed?.diagnostics ?? []).map((diagnostic) => ({ code: diagnostic.code, severity: diagnostic.severity, message: retained(String(diagnostic.message ?? "")).slice(0, 400) })) });
};
// Each scenario has one session, which its outcome names, so the events leave
// out the keys that only repeat it.
const repeated = ["dashpot.level", "dashpot.agent_session.harness", "dashpot.agent_session.id"];
const eventLog = async (scenario, sessions) => {
  const events = new Map();
  for (const dir of Object.values(worktrees)) {
    const ran = await run(dashpotCommand(), ["events", "--json"], { cwd: dir });
    for (const line of ran.stdout.split("\n")) {
      const event = parseJson(line);
      if (!event || !sessions.includes(event["dashpot.agent_session.id"]) || event["event.name"] === "process.start") continue;
      const kept = Object.fromEntries(Object.entries(event).filter(([key, value]) => value !== null && !repeated.includes(key)
        && (key === "time" || key === "event.name" || key === "error.type" || key === "process.exit.code" || key.startsWith("dashpot."))));
      const key = `${event.time}|${event["event.name"]}|${event["dashpot.process.kind"]}`;
      if (!events.has(key)) events.set(key, parseJson(retained(JSON.stringify(kept))));
    }
  }
  return trace("dashpot.events", { scenario, events: [...events.values()].sort((a, b) => a.time.localeCompare(b.time)) });
};

// An interactive terminal hosted by `script`, started in the fixture root,
// outside every checkout. Its screen goes to a log in the fixture root; the
// trace keeps only a labelled tail.
const terminals = [];
const terminal = (name, args, cwd = root) => {
  // The pseudo-terminal gets a size first, which the TUI needs to draw.
  const child = spawn("script", ["-qfec", `stty cols 160 rows 50; exec ${["codex", ...args].map((arg) => `'${arg.replace(/'/g, "'\\''")}'`).join(" ")}`, "/dev/null"],
    { cwd, env: { ...env, TERM: "xterm-256color", COLUMNS: "160", LINES: "50" }, stdio: ["pipe", "pipe", "pipe"] });
  const logPath = path.join(root, `terminal-${name}.log`);
  let screen = "";
  const handle = { name, child, exited: null, seen: 0, exitedAt: null,
    text: () => screen,
    type: async (text) => { trace("terminal.type", { name, text: retained(text) }); child.stdin.write(text); await delay(700); child.stdin.write("\r"); await delay(300); },
    key: (text, label) => { trace("terminal.key", { name, key: label }); child.stdin.write(text); },
    // The TUI elides long paths with an ellipsis, past the reach of the
    // placeholders, so an elided word is dropped.
    screen: (label) => trace("screen", { name, label, tail: retained(screen.slice(-1500)).replace(/\S*\u2026/g, "\u2026").replace(/\s+/g, " ") }) };
  const keep = (chunk) => { const text = stripAnsi(String(chunk)); appendFileSync(logPath, text); screen = (screen + text).slice(-40000); };
  child.stdout.on("data", keep);
  child.stderr.on("data", keep);
  child.on("exit", (status, signal) => { handle.exited = { status, signal }; handle.exitedAt = Date.now(); trace("terminal.exit", { name, status, signal }); });
  terminals.push(handle);
  trace("terminal.start", { name, args: args.map(retained), scriptPid: child.pid, cwd: retained(cwd) });
  return handle;
};
const exitTerminal = async (handle) => {
  if (handle.exited) return;
  await handle.type("/exit");
  if (!(await settle(() => handle.exited, `${handle.name} exit`, 15000))) {
    handle.screen(`${handle.name}-exit`);
    handle.key("\u0003", "ctrl-c"); await delay(500); handle.key("\u0003", "ctrl-c");
    await settle(() => handle.exited, `${handle.name} interrupt exit`, 10000);
  }
};
const submitted = (since, label) => hookSince(since, (record) => record.event === "UserPromptSubmit" && !record.payload.agent_id)
  && modelRequests.find((record) => record.receipt > since && record.label === label);
const turnEnded = (since, session) => hookSince(since, (record) => record.event === "Stop" && !record.payload.agent_id && (!session || record.payload.session_id === session));
const probeFor = (name) => modelRequests.find((record) => record.probe?.label === name)?.probe ?? null;
const promptTurn = async (tui, label, session) => {
  const since = mark();
  await tui.type(`SPIKE:${label}`);
  await settle(() => submitted(since, label) && turnEnded(since, session), `${label} Stop`, 90000);
  await delay(500);
};
// A plain terminal's first turn: its positional prompt, in the Worktree named.
const firstTurn = async (name, cwd, label) => {
  const since = mark();
  const tui = terminal(name, ["-C", cwd, `SPIKE:${label}`]);
  await settle(() => turnEnded(since), `${label} Stop`, 120000);
  await delay(1000);
  const session = hookSince(since, (record) => record.event === "SessionStart")?.payload.session_id ?? null;
  trace("first.turn", { name, label, session });
  return { tui, session };
};
// A resumed terminal shows a read-only transcript while another Codex
// process (the daemon or a terminal client) still holds the thread, and a
// person presses `r` to retry. The runner records that screen, then presses
// `r` about every 3.5 s: 1.5 s after each refusal it presses, then watches for
// 2 s and, unrefused, 1 s more for the prompt. A retry that resumes the
// thread without sending the prompt given on the command line has it typed.
const asked = (label) => modelRequests.some((record) => record.label === label && record.step === 0);
const resumeWithRetries = async (handle, label, timeout = 200000) => {
  const started = Date.now();
  const presses = [];
  let conflicts = 0;
  let typed = false;
  let firstConflictAt = null;
  while (Date.now() - started < timeout && !handle.exited) {
    if (asked(label)) break;
    const fresh = handle.text().slice(handle.seen);
    if (/open in another app/i.test(fresh)) {
      conflicts += 1;
      firstConflictAt ??= Date.now();
      if (conflicts === 1) handle.screen(`${handle.name}-conflict`);
      handle.seen = handle.text().length;
      await delay(1500);
      if (asked(label)) break;
      handle.key("r", "r");
      presses.push(Date.now());
      await delay(2000);
      if (!asked(label) && !/open in another app/i.test(handle.text().slice(handle.seen))) {
        await delay(1000);
        if (!asked(label) && !/open in another app/i.test(handle.text().slice(handle.seen))) { typed = true; await handle.type(`SPIKE:${label}`); }
      }
      continue;
    }
    await delay(200);
  }
  const host = codexProcesses().find((entry) => entry.comm.startsWith("codex") && entry.ppid === handle.child.pid) ?? null;
  return trace("resume.started", { name: handle.name, label, met: asked(label), conflicts, presses, typed, firstConflictAt,
    firstRequestAt: modelRequests.find((record) => record.label === label)?.receiptTime ?? null, ms: Date.now() - started, hostPid: host?.pid ?? null, daemonPid: daemonPid() });
};

const freePort = async () => {
  const probe = net.createServer();
  probe.listen(0, "127.0.0.1");
  await once(probe, "listening");
  const port = probe.address().port;
  probe.close();
  return port;
};
// A JSON-RPC client over a WebSocket: loopback TCP, or the daemon's control
// socket, which speaks WebSocket over a Unix domain socket.
const rpcClient = async (name, socket) => {
  let nextId = 0;
  const pending = new Map();
  const listeners = [];
  socket.on((text) => {
    const parsed = parseJson(text);
    if (parsed === null) return;
    if (parsed.id !== undefined && pending.has(parsed.id)) { pending.get(parsed.id)(parsed); pending.delete(parsed.id); return; }
    if (parsed.method) for (const listener of listeners) listener(parsed, Date.now());
  });
  const send = (method, params = {}, onReply = null) => {
    const id = ++nextId;
    if (onReply) pending.set(id, onReply);
    socket.send(JSON.stringify({ id, method, params }));
    return id;
  };
  const call = (method, params = {}, timeout = 30000) => Promise.race([
    new Promise((resolve) => send(method, params, resolve)),
    delay(timeout).then(() => ({ error: { message: `${method} timed out` } })),
  ]);
  const init = await call("initialize", { clientInfo: { name: `dashpot-717-${name}`, version: "0" }, capabilities: { experimentalApi: true } });
  socket.send(JSON.stringify({ method: "initialized", params: {} }));
  trace("client.connect", { client: name, transport: socket.transport, error: init.error ?? null });
  assert(init.result, `${name} initialized: ${JSON.stringify(init)}`);
  return { name, call, send, onNotification: (listener) => listeners.push(listener), close: () => socket.close() };
};
const tcpClient = async (name, port) => {
  const socket = new WebSocket(`ws://127.0.0.1:${port}`);
  await once(socket, "open");
  return rpcClient(name, { transport: "loopback-websocket", on: (listener) => socket.addEventListener("message", (message) => listener(message.data)), send: (text) => socket.send(text), close: () => socket.close() });
};
// The advertised socket path is a symlink to the socket Codex binds in its
// shared daemon directory; a fixture path can be too long to connect to.
const daemonClient = async (name) => {
  const socket = await connectUnixWebSocket(realpathSync(socketPath));
  return rpcClient(name, { transport: "unix-websocket", on: (listener) => socket.on("message", listener), send: (text) => socket.send(text), close: () => socket.close() });
};

// The observer: a daemon client that never subscribes to a thread. It keeps
// every `thread/closed` and `thread/started` notification.
let observer = null;
const closedAt = new Map();
const startObserver = async () => {
  observer = await daemonClient("observer");
  observer.onNotification((message, at) => {
    if (message.method === "thread/closed") {
      const thread = message.params?.threadId ?? null;
      if (!closedAt.has(thread)) closedAt.set(thread, at);
      trace("notification", { method: message.method, thread, at });
    } else if (message.method === "thread/started") {
      const thread = message.params?.thread ?? {};
      trace("notification", { method: message.method, thread: thread.id ?? null, at, cwd: retained(thread.cwd ?? ""), ephemeral: thread.ephemeral ?? null });
    }
  });
};
const scenarios = [];
const scenario = (name, runScenario) => scenarios.push({ name, run: runScenario });
// The skill's resume command, less its cache options: they make the session
// run in its own client rather than on the daemon.
const launchOptions = ["--sandbox", "workspace-write", "-c", `sandbox_workspace_write.writable_roots=${JSON.stringify([worktreeRoot, gitDir])}`,
  "-c", "sandbox_workspace_write.network_access=true"];
// How long the settler of a deferred end watches the daemon, with a margin.
const SETTLED = 13000;

const startDaemon = async () => {
  const started = await run("codex", ["app-server", "daemon", "start"]);
  trace("daemon.start", { status: started.status });
  await waitFor(() => existsSync(socketPath) && daemonPid(), "daemon control socket", 30000);
  ownSharedEntries.add(path.basename(realpathSync(socketPath)));
  trace("daemon.ready", { pid: daemonPid(), sharedSocket: path.dirname(realpathSync(socketPath)) === sharedDaemonDir });
  await startObserver();
};
const stopDaemon = async () => {
  if (observer) { observer.close(); observer = null; }
  const pid = daemonPid();
  const at = Date.now();
  const stopped = await run("codex", ["app-server", "daemon", "stop"]);
  await settle(() => !pid || !existsSync(`/proc/${pid}`), "daemon gone", 30000);
  return trace("daemon.stop", { pid, status: stopped.status, at, goneAt: Date.now() });
};
scenario("daemon-start", startDaemon);

// One bound session: a plain terminal in Issue Worktree A runs `work start`
// and exits, which leaves its thread to the daemon's idle unload.
let nextIssue = 0;
const boundSession = async (name) => {
  const issue = ++nextIssue;
  plan(`${name}-first`, [{ work: `start-${issue}` }]);
  plan(`${name}-resume`, [{ work: "show" }]);
  plan(`${name}-again`, [{ work: "show" }]);
  const { tui, session } = await firstTurn(`${name}-t1`, issueA, `${name}-first`);
  await view(name, "bound");
  const exitMark = mark();
  await exitTerminal(tui);
  return { name, issue, session, exitMark, exitedAt: tui.exitedAt };
};
const unloaded = async ({ name, session, exitMark }) => {
  await settle(() => sessionEnd(exitMark, session) && closedAt.has(session), `${name} unload`, 100000);
  return sessionEnd(exitMark, session)?.receiptTime ?? Date.now();
};
const resumeArguments = (session, { target = issueA, options = [], label = null }) => ["resume", session, "-C", target, ...options, ...(label ? [`SPIKE:${label}`] : [])];
const resumedTurn = async (bound, options) => {
  const since = mark();
  const label = `${bound.name}-resume`;
  const tui = terminal(`${bound.name}-t2`, resumeArguments(bound.session, { ...options, label }));
  await settle(() => turnEnded(since, bound.session), `${label} Stop`, 60000);
  return tui;
};
const finish = async (bound, extra = {}) => {
  await eventLog(bound.name, [bound.session]);
  trace("outcome", { scenario: bound.name, install, issue: bound.issue, session: bound.session, exitedAt: bound.exitedAt, closedAt: closedAt.get(bound.session) ?? null,
    hooks: hookTimeline(bound.session), probes: Object.fromEntries([["first", "first.0"], ["resume", "resume.0"], ["again", "again.0"], ["restarted", "again.1"]]
      .map(([step, probe]) => [step, probeFor(`${bound.name}-${probe}`)?.work ?? null])), ...extra });
};
// After the settler's deadline: what the view shows, and what the resumed
// session's own `work show` says in another turn.
const afterDeadline = async (bound, tui, endedAt) => {
  await waitFor(() => Date.now() >= endedAt + SETTLED, `${bound.name} deadline`, 60000);
  await view(bound.name, "settled");
  await promptTurn(tui, `${bound.name}-again`, bound.session);
};
// The end of a session in its own client: that client publishes `SessionEnd`.
const quitClient = async (bound, tui) => {
  const since = mark();
  await exitTerminal(tui);
  await settle(() => sessionEnd(since, bound.session), `${bound.name} client SessionEnd`, 30000);
  await delay(1000);
  await view(bound.name, "ended");
};
// The end of a daemon-hosted one: the daemon unloads it again.
const secondUnload = async (bound, tui) => {
  const since = mark();
  await exitTerminal(tui);
  await settle(() => sessionEnd(since, bound.session), `${bound.name} second unload`, 100000);
  await delay(SETTLED);
  await view(bound.name, "ended");
};

const under = (name, installs_, runScenario) => { for (const which of installs_) scenario(`${name}-${which}`, () => { useInstall(which); return runScenario(`${name}-${which}`); }); };
under("retry", ["base", "head"], async (name) => {
  const bound = await boundSession(name);
  const label = `${name}-resume`;
  const tui = terminal(`${name}-t2`, resumeArguments(bound.session, { options: launchOptions, label }));
  const since = bound.exitMark;
  await resumeWithRetries(tui, label);
  await settle(() => hookSince(since, (record) => record.event === "SessionStart" && record.payload.session_id === bound.session), `${label} SessionStart`, 60000);
  await afterDeadline(bound, tui, await unloaded(bound));
  await quitClient(bound, tui);
  await finish(bound);
});
under("client", ["base", "head"], async (name) => {
  const bound = await boundSession(name);
  const endedAt = await unloaded(bound);
  const tui = await resumedTurn(bound, { options: launchOptions });
  await afterDeadline(bound, tui, endedAt);
  await quitClient(bound, tui);
  await finish(bound);
});
under("daemon", ["base", "head"], async (name) => {
  const bound = await boundSession(name);
  const endedAt = await unloaded(bound);
  const tui = await resumedTurn(bound, {});
  await afterDeadline(bound, tui, endedAt);
  await secondUnload(bound, tui);
  await finish(bound);
});
under("elsewhere", ["head"], async (name) => {
  const bound = await boundSession(name);
  const endedAt = await unloaded(bound);
  const tui = await resumedTurn(bound, { target: issueB });
  await afterDeadline(bound, tui, endedAt);
  await secondUnload(bound, tui);
  await finish(bound);
});
// What a told session does if it is still on the Issue: start, then check.
const startAgain = ({ name, issue }) => plan(`${name}-again`, [{ work: `start-${issue}` }, { work: "show" }]);
const lateResume = async (name, options) => {
  const bound = await boundSession(name);
  startAgain(bound);
  const endedAt = await unloaded(bound);
  await waitFor(() => Date.now() >= endedAt + SETTLED, `${name} deadline`, 60000);
  await view(name, "settled");
  const tui = await resumedTurn(bound, options);
  await promptTurn(tui, `${name}-again`, bound.session);
  await view(name, "restarted");
  return { bound, tui };
};
under("late", ["head"], async (name) => {
  const { bound, tui } = await lateResume(name, { options: launchOptions });
  await quitClient(bound, tui);
  await finish(bound);
});
under("park", ["head"], async (name) => {
  const { bound, tui } = await lateResume(name, {});
  await secondUnload(bound, tui);
  await finish(bound);
});
under("idle", ["head"], async (name) => {
  const bound = await boundSession(name);
  const endedAt = await unloaded(bound);
  startAgain(bound);
  const tui = terminal(`${name}-t2`, resumeArguments(bound.session, { options: launchOptions }));
  await afterDeadline(bound, tui, endedAt);
  await view(name, "restarted");
  await quitClient(bound, tui);
  await finish(bound);
});
under("quit", ["head"], async (name) => {
  const bound = await boundSession(name);
  const endedAt = await unloaded(bound);
  const tui = await resumedTurn(bound, { options: launchOptions });
  await quitClient(bound, tui);
  await waitFor(() => Date.now() >= endedAt + SETTLED, `${name} deadline`, 60000);
  await view(name, "settled");
  const since = mark();
  const reopened = terminal(`${name}-t3`, resumeArguments(bound.session, { label: `${name}-again` }));
  await settle(() => turnEnded(since, bound.session), `${name}-again Stop`, 60000);
  await exitTerminal(reopened);
  await settle(() => sessionEnd(since, bound.session), `${name} last unload`, 100000);
  await delay(1000);
  await finish(bound);
});
under("attach", ["base", "head"], async (name) => {
  const bound = await boundSession(name);
  const tui = await resumedTurn(bound, {});
  const ended = sessionEnd(bound.exitMark, bound.session);
  assert(ended, `${name}: the resume ended the loaded thread first`);
  await afterDeadline(bound, tui, ended.receiptTime);
  await secondUnload(bound, tui);
  await finish(bound);
});
under("outlive", ["head"], async (name) => {
  const bound = await boundSession(name);
  const endedAt = await unloaded(bound);
  const tui = await resumedTurn(bound, { options: launchOptions });
  const stopped = await stopDaemon();
  await waitFor(() => Date.now() >= endedAt + SETTLED, `${name} deadline`, 60000);
  await view(name, "settled");
  await promptTurn(tui, `${name}-again`, bound.session);
  await quitClient(bound, tui);
  await finish(bound, { stoppedAt: stopped.at, goneAt: stopped.goneAt });
  await startDaemon();
});
under("stop", ["head"], async (name) => {
  const bound = await boundSession(name);
  await unloaded(bound);
  const tui = await resumedTurn(bound, {});
  const stopped = await stopDaemon();
  await waitFor(() => Date.now() >= stopped.goneAt + SETTLED, `${name} deadline`, 60000);
  await view(name, "settled");
  await finish(bound, { stoppedAt: stopped.at, goneAt: stopped.goneAt });
  if (!tui.exited) tui.child.kill("SIGTERM");
});

const scripts = ["codex-717/run.mjs", ...["hook.mjs", "command.mjs", "ancestry.mjs", "uds-websocket.mjs"].map((file) => `codex-663/${file}`)];
const modules = ["hook.py", ...["hook_publish.py", "hook_records.py", "hook_scan.py", "deferred_end.py", "session_exits.py", "work.py", "work_store.py", "work_reconciliation.py", "liveness.py", "processes.py", "harnesses.py", "ended_run_notices.py"]
  .map((file) => `sessions/${file}`)].map((file) => `src/dashpot/${file}`);
const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");
const digests = () => Object.fromEntries([...scripts.map((file) => [file, path.resolve(here, "..", file)]), ...modules.map((file) => [file, path.join(checkout, file)])]
  .map(([name, file]) => [name, sha(readFileSync(file))]));
// The base install must be the base commit's code: each module it imports is
// compared with Git's copy.
const baseDigests = () => {
  const source = path.resolve(installs.base, "..", "..");
  // The base commit has no notices, and no module for them.
  return Object.fromEntries(modules.filter((file) => !file.endsWith("ended_run_notices.py")).map((file) => {
    const committed = sha(execFileSync("git", ["-C", checkout, "show", `${baseCommit}:${file}`]));
    assert.equal(sha(readFileSync(path.join(source, file))), committed, `the base install's ${file} is the base commit's`);
    return [file, committed];
  }));
};
try {
  trace("environment", { version, platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version,
    binaryTarget: retained(execFileSync("readlink", ["-f", binary], { encoding: "utf8" }).trim()), binarySHA256: sha(readFileSync(binary)),
    dashpot: { version: dashpotSync(["--version"]).stdout.trim(), head: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
      dirtySource: execFileSync("git", ["-C", checkout, "status", "--porcelain", "--", "src", "scripts"], { encoding: "utf8" }).trim().split("\n").filter(Boolean) },
    base: { revision: baseCommit, sourceSHA256: baseDigests() },
    hookEvents, matchedHooks, launchOptions, scenarios: scenarios.map((entry) => entry.name).filter((name) => !selected || selected.has(name) || name === "daemon-start"),
    sharedDaemonDirBefore: sharedBefore.length, sourceSHA256: digests() });

  // Setup: trust the fixture hooks through the ledger on a loopback server.
  trace("scenario", { name: "hook-trust" });
  const port = await freePort();
  const trustServer = spawn("codex", ["app-server", "--listen", `ws://127.0.0.1:${port}`], { cwd: fixture, env, stdio: ["ignore", "pipe", "pipe"] });
  let trustBanner = "";
  trustServer.stderr.on("data", (chunk) => { trustBanner += chunk; });
  trustServer.stdout.on("data", () => {});
  await waitFor(() => trustBanner.includes("listening on"), "trust server listening", 20000);
  const trust = await tcpClient("trust", port);
  const listed = await trust.call("hooks/list", { cwds: [fixture] });
  const entries = listed.result?.data?.[0]?.hooks ?? [];
  assert.equal(entries.length, hookEvents.length + matchedHooks.length, `fixture hooks listed: ${JSON.stringify(listed.error ?? listed.result)}`);
  appendFileSync(configPath, "\n" + entries.map((entry) => `[hooks.state.${JSON.stringify(entry.key)}]\ntrusted_hash = ${JSON.stringify(entry.currentHash)}\n`).join("\n"));
  const relisted = (await trust.call("hooks/list", { cwds: [fixture] })).result?.data?.[0]?.hooks ?? [];
  trace("hooks.list", { after: relisted.map((entry) => [entry.eventName, entry.trustStatus, entry.enabled]) });
  assert(relisted.every((entry) => entry.trustStatus === "trusted"), "fixture hooks trusted through the ledger");
  trust.close();
  trustServer.kill("SIGTERM");
  await once(trustServer, "exit");
  await delay(500);

  for (const { name, run: runScenario } of scenarios) {
    if (selected && !selected.has(name) && name !== "daemon-start") continue;
    trace("scenario", { name });
    try { await runScenario(); trace("scenario.end", { name, ok: true }); } catch (error) {
      trace("scenario.end", { name, ok: false, error: retained(String(error?.stack ?? error)).slice(0, 600) });
      console.log(`Scenario ${name} failed: ${error}`);
    }
    for (const handle of terminals) { if (!handle.exited) { try { handle.child.kill("SIGTERM"); } catch {} } }
    await delay(500);
  }
  trace("sources.after", { sourceSHA256: digests() });
  console.log(`Scenarios completed: ${root}`);
} catch (error) {
  trace("runner.error", { error: retained(String(error?.stack ?? error)).slice(0, 2000) });
  throw error;
} finally {
  if (observer) { try { observer.close(); } catch {} }
  for (const handle of terminals) { if (!handle.exited) { try { handle.child.kill("SIGTERM"); } catch {} } }
  if (daemonPid()) spawnSync("codex", ["app-server", "daemon", "stop"], { cwd: fixture, env, timeout: 60000 });
  await delay(1000);
  const left = codexProcesses();
  trace("cleanup.left", { processes: left.map((entry) => ({ pid: entry.pid, comm: entry.comm })) });
  for (const entry of left) {
    trace("cleanup.kill", { pid: entry.pid, comm: entry.comm });
    try { process.kill(entry.pid, "SIGKILL"); } catch {}
  }
  await delay(500);
  trace("cleanup.remaining", { pids: codexProcesses().map((entry) => entry.pid) });
  const sharedAfter = sharedEntries();
  const own = (name) => ownSharedEntries.has(name.replace(/\.lock$/, ""));
  trace("shared-daemon-dir", { ownBound: ownSharedEntries.size > 0, ownLeft: sharedAfter.filter(own).length, ownBefore: sharedBefore.filter(own).length,
    othersAdded: sharedAfter.filter((name) => !own(name) && !sharedBefore.includes(name)).length, othersRemoved: sharedBefore.filter((name) => !own(name) && !sharedAfter.includes(name)).length });
  sink.server.closeAllConnections(); sink.server.close(); model.server.closeAllConnections(); model.server.close();
  trace("artifact", { root });
  console.log(`Metadata trace: ${tracePath}`);
  writeFileSync(path.join(root, "done"), "");
  if (process.env.SPIKE_REMOVE_FIXTURE === "1") rmSync(root, { recursive: true });
}
