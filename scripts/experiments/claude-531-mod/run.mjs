// Mod experiment for Issue #531: what a Claude Code mod's `session.state` event
// tells about a permission prompt, and what observing it costs or changes.
// Drives a pinned Claude Code binary with an isolated configuration directory
// against a loopback model, with the observing mod of `plugin/` installed from
// a local marketplace. Like `claude-531-listing/run.mjs` it runs in a network
// namespace that has only loopback, where it serves DNS and a stand-in for
// every HTTPS host itself. Every login is made up here.
// The mod writes each state it hears, with the time, to a file of its own; the
// runner notes when a prompt's hook ran, when the prompt was drawn, when it
// typed the answer and when the approved command began and ended. A trace record
// joins the two for one session, and the verifier does the comparing.
//
// Usage: node run.mjs <directory of retained binaries> <version> <older version> [part ...]
// Launch it outside every harness session, in the namespace:
//   mkdir -p <upper>/claude-code <work>
//   setsid -f unshare -Unm --map-current-user --keep-caps sh -c '
//     mount -t overlay overlay -o userxattr,lowerdir=/etc,upperdir=<upper>,workdir=<work> /etc
//     ip link set lo up; echo 0 > /proc/sys/net/ipv4/ip_unprivileged_port_start
//     exec setpriv --ambient-caps=-all --inh-caps=-all --bounding-set=-all node run.mjs ...'
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { execFile, execFileSync, spawn } from "node:child_process";
import dgram from "node:dgram";
import { once } from "node:events";
import { appendFileSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import https from "node:https";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../claude-162/ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const experiments = path.resolve(here, "..");
const checkout = path.resolve(here, "..", "..", "..");
const tmpParent = os.tmpdir();
assert(tmpParent !== "/tmp", "Set TMPDIR to a private directory: the trace scrubs its path");
assert.equal(readFileSync("/proc/net/route", "utf8").trim().split("\n").length, 1, "Run this in a network namespace with only loopback");
const root = mkdtempSync(path.join(tmpParent, "dashpot-claude-531m-"));
// Claude Code's sockets need a short path, or it falls back to a shared one.
const runtime = mkdtempSync("/tmp/dp531m-");
console.log(`Isolated fixture: ${root} (runtime ${runtime})`);
const fixture = path.join(root, "repository");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const dashed = (directory) => directory.replace(/[^A-Za-z0-9]/g, "-");
const retained = (text) => text.replaceAll(root, "$ROOT").replaceAll(dashed(root), "$ROOT").replaceAll(runtime, "$RUNTIME").replaceAll(tmpParent, "$TMPDIR")
  .replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const [versions, expectedVersion, olderVersion, ...chosen] = process.argv.slice(2);
assert(versions && path.isAbsolute(versions) && expectedVersion && olderVersion, "Pass the directory of retained binaries, the version and an older one");
const above = ancestry(process.ppid, 64, 1);
const host = above.find((entry) => entry.comm === "claude" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!host, `Run this outside every Claude Code session: pid ${host?.pid} is ${host?.comm}`);
for (const key of ["CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID"]) assert(!process.env[key], `Run this from a scrubbed environment: ${key} is set`);

const binary = path.join(versions, expectedVersion);
const launchers = {};
for (const [name, target] of [["claude", binary], ["claude-older", path.join(versions, olderVersion)]]) {
  mkdirSync(path.join(root, name));
  launchers[name] = path.join(root, name, "claude");
  symlinkSync(target, launchers[name]);
}
const launcher = launchers.claude;
const configurations = { mod: path.join(root, "config-mod"), bare: path.join(root, "config-bare") };
const env = {
  PATH: `${path.dirname(launcher)}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: path.join(root, "home"),
  XDG_CONFIG_HOME: path.join(root, "xdg-config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  XDG_RUNTIME_DIR: runtime,
  TMPDIR: path.join(root, "tmp"),
  CLAUDE_CONFIG_DIR: configurations.mod,
  ANTHROPIC_API_KEY: "fixture-unused",
  DISABLE_AUTOUPDATER: "1",
  DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
  NODE_EXTRA_CA_CERTS: path.join(root, "ca.pem"),
  TERM: "xterm-256color",
};
for (const dir of [fixture, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR]) mkdirSync(dir, { recursive: true });
const version = execFileSync(binary, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
writeFileSync(path.join(fixture, "README.md"), "Fixture\n");
git("init", "--initial-branch=main");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");

// The fixture model: the latest `SPIKE:<label>` text selects a sequence whose
// steps are answered one by one. A task notification ends the turn it wakes.
const slow = path.join(here, "slow.sh");
const command = path.join(experiments, "claude-162", "command.mjs");
const marks = path.join(root, "marks");
mkdirSync(marks);
// `node` is allowed by a rule; `bash` is not, so it raises the prompt.
const allowed = (label, hold) => ({ tool: "Bash", input: { command: `node ${command} ${label} ${hold}`, description: "Fixture step", timeout: 300000 } });
const ask = (mark, seconds = 0) => ({ tool: "Bash", input: { command: `bash ${slow} ${path.join(marks, mark)} ${seconds}`, description: "Fixture ask", timeout: 300000 } });
const delegate = (child, background) => ({ tool: "Agent", input: { description: `Fixture ${child}`, prompt: `SPIKE:${child}`, subagent_type: "general-purpose", run_in_background: background } });
const times = (count, each) => Array.from({ length: count }, (_, index) => each(index + 1));
const ASKS = 10;
const sequences = {
  steadyone: () => [allowed("print", 1000)],
  "main-beside-child": (tag) => [delegate(`steady-${tag}`, true), ...times(ASKS, (n) => ask(`${tag}-${n}`))],
  "foreground-child": (tag) => [delegate(`asks-${tag}`, false)],
  "background-child": (tag) => [delegate(`asks-${tag}`, true)],
  "background-child-main-busy": (tag) => [delegate(`asks-${tag}`, true), ...times(20, (n) => allowed(`${tag}-main-${n}`, 3000))],
  "child-beside-child": (tag) => [delegate(`steady-${tag}`, true), delegate(`asks-${tag}`, true)],
  "two-children": (tag) => [[delegate(`asks-${tag}a`, true), delegate(`asks-${tag}b`, true)]],
  "main-and-child": (tag) => [delegate(`asks-${tag}b`, true), ...times(ASKS, (n) => ask(`${tag}a-${n}`))],
  "two-calls": (tag) => times(ASKS, (n) => [ask(`${tag}a-${n}`), ask(`${tag}b-${n}`)]),
  asks: (tag) => times(ASKS, (n) => ask(`${tag}-${n}`)),
  steady: (tag) => times(30, (n) => allowed(`${tag}-steady-${n}`, 2500)),
  ask: (tag) => [ask(tag, 6)],
  child: (tag) => [delegate(`ask-${tag}`, true)],
  quick: (tag) => [ask(tag)],
  question: () => [{ tool: "AskUserQuestion", input: { questions: [{ question: "Which fixture?", header: "Fixture", multiSelect: false, options: [{ label: "First", description: "One" }, { label: "Second", description: "Two" }] }] } }],
  plan: () => [{ say: "# Fixture plan\n\nDo nothing.", tool: "ExitPlanMode", input: {} }],
};
const planned = (label) => {
  const name = Object.keys(sequences).sort((left, right) => right.length - left.length).find((key) => label === key || label?.startsWith(`${key}-`));
  return name && sequences[name](label.slice(name.length + 1));
};
const body = async (req) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  return raw ? JSON.parse(raw) : {};
};
// When the model handed over the call that asks for a mark.
const served = {};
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
    const parts = typeof message.content === "string" ? [{ type: "text", text: message.content }] : message.content ?? [];
    for (const part of parts) {
      if (part.type !== "text") continue;
      const match = part.text?.includes("<task-notification>") ? [null, "wake"] : part.text?.match(/SPIKE:([a-z0-9-]+)/);
      if (match) { label = match[1]; latestUser = index; }
    }
  });
  const answered = messages.slice(latestUser + 1).filter((message) => message.role === "assistant" && Array.isArray(message.content) && message.content.some((part) => part.type === "tool_use")).length;
  const step = tools.includes("Bash") ? planned(label)?.[answered] : undefined;
  const calls = step ? [step].flat() : [];
  for (const call of calls) if (!tools.includes(call.tool)) trace("model.unlisted", { label, tool: call.tool });
  const message = { id: `msg_${randomUUID()}`, type: "message", role: "assistant", model: payload.model ?? "fixture", stop_sequence: null };
  const content = calls.length ? calls.flatMap((call) => [...(call.say ? [{ type: "text", text: call.say }] : []), { type: "tool_use", id: `toolu_${randomUUID().replaceAll("-", "")}`, name: call.tool, input: call.input }]) : [{ type: "text", text: "Fixture complete." }];
  const reason = calls.length ? "tool_use" : "end_turn";
  for (const call of calls) { const mark = call.input.command?.match(/marks\/(\S+)/)?.[1]; if (mark) served[mark] = Date.now(); }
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
// What the settings hooks publish: when a session began, and when one asked.
const hooks = [];
const sink = await listen(async (req, res) => {
  hooks.push(await body(req));
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

// Every name looked up here answers with loopback, where a stand-in listens. It
// answers a login refresh, and serves the model to a session with a login.
const NAMES = ["anthropic.com", "*.anthropic.com", "claude.com", "*.claude.com", "claude.ai", "*.claude.ai"];
const openssl = (...args) => execFileSync("openssl", args, { cwd: root, stdio: "pipe" });
openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-days", "2", "-subj", "/CN=Fixture CA");
openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "host.key", "-out", "host.csr", "-subj", "/CN=fixture");
writeFileSync(path.join(root, "san.cnf"), `subjectAltName=${NAMES.map((name) => `DNS:${name}`).join(",")}\n`);
openssl("x509", "-req", "-in", "host.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out", "host.pem", "-days", "2", "-extfile", "san.cnf");
const resolver = readFileSync("/etc/resolv.conf", "utf8").match(/^nameserver\s+(127\.\S+)/m)?.[1];
assert(resolver, "The stand-in DNS server needs a loopback nameserver to take the place of");
const dns = dgram.createSocket("udp4");
let lookups = [];
let requests = [];
dns.on("message", (query, peer) => {
  const labels = [];
  let at = 12;
  while (query[at]) { labels.push(query.subarray(at + 1, at + 1 + query[at]).toString()); at += query[at] + 1; }
  const type = query.readUInt16BE(at + 1);
  lookups.push(labels.join("."));
  const answer = type === 1 ? Buffer.from([0xc0, 12, 0, 1, 0, 1, 0, 0, 0, 1, 0, 4, 127, 0, 0, 1]) : Buffer.alloc(0);
  dns.send(Buffer.concat([Buffer.from([query[0], query[1], 0x81, 0x80, 0, 1, 0, type === 1 ? 1 : 0, 0, 0, 0, 0]), query.subarray(12, at + 5), answer]), peer.port, peer.address);
});
dns.bind(53, resolver);
await once(dns, "listening");
const authority = https.createServer({ key: readFileSync(path.join(root, "host.key")), cert: readFileSync(path.join(root, "host.pem")) }, async (req, res) => {
  const { pathname } = new URL(req.url, "https://fixture");
  requests.push(`${req.method} ${req.headers.host}${pathname}`);
  if (!/oauth\/token$/.test(pathname)) return respond(req, res).catch(() => res.end());
  for await (const chunk of req) void chunk;
  res.writeHead(200, { "content-type": "application/json" });
  res.end(JSON.stringify({ token_type: "Bearer", access_token: "sk-ant-oat01-renewed", refresh_token: "sk-ant-ort01-renewed", expires_in: 28800, scope: "user:inference user:profile" }));
});
authority.on("tlsClientError", () => {});
authority.listen(443, "127.0.0.1");
await once(authority, "listening");

const handler = { type: "command", command: `${process.execPath} ${path.join(here, "hook.mjs")}`, timeout: 60 };
const settings = { env: { ANTHROPIC_BASE_URL: model.url }, permissions: { allow: ["Bash(node:*)", "Agent"] },
  hooks: Object.fromEntries(["SessionStart", "SessionEnd", "PermissionRequest"].map((event) => [event, [{ hooks: [handler] }]])) };
const known = { hasCompletedOnboarding: true, theme: "dark", customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] }, projects: { [fixture]: { hasTrustDialogAccepted: true, allowedTools: [] } } };
for (const directory of Object.values(configurations)) {
  mkdirSync(directory);
  writeFileSync(path.join(directory, "settings.json"), JSON.stringify(settings, null, 2));
  writeFileSync(path.join(directory, ".claude.json"), JSON.stringify(known, null, 2));
}
// The mod, in a marketplace of the fixture's own.
const plugin = path.join(root, "marketplace", "plugins", "state-observer");
cpSync(path.join(here, "plugin"), plugin, { recursive: true });
mkdirSync(path.join(root, "marketplace", ".claude-plugin"));
writeFileSync(path.join(root, "marketplace", ".claude-plugin", "marketplace.json"), JSON.stringify({ name: "fixture", owner: { name: "Fixture" }, plugins: [{ name: "state-observer", source: "./plugins/state-observer", description: "Fixture" }] }));

const run = (file, args, options) => new Promise((resolve) => execFile(file, args, { cwd: fixture, env, maxBuffer: 1 << 26, timeout: 60000, ...options }, (error, stdout, stderr) => resolve({ exit: error?.code ?? 0, stdout, stderr })));
const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const sources = ["claude-162/ancestry.mjs", "claude-162/command.mjs", "claude-531-mod/hook.mjs", "claude-531-mod/plugin/hooks/register.js", "claude-531-mod/run.mjs", "claude-531-mod/slow.sh"].map((name) => `scripts/experiments/${name}`);
trace("environment", {
  version, olderVersion, platform: os.platform(), node: process.version, cores: os.cpus().length, binarySHA256: sha(binary), asks: ASKS,
  flags: Object.keys(env).filter((key) => /^(DISABLE|CLAUDE_CODE)_/.test(key)),
  sourceSHA256: Object.fromEntries(sources.filter((file) => existsSync(path.join(checkout, file))).map((file) => [file, sha(path.join(checkout, file))])),
});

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
const terminal = (args, set, executable = launcher, prefix = "", directory = fixture) => {
  const child = spawn("script", ["-qfec", `stty cols 120 rows 40; exec ${prefix} ${executable} ${args.join(" ")}`, "/dev/null"], { cwd: directory, env: set, stdio: ["pipe", "pipe", "ignore"] });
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
// One session, with a directory of its own for what its mod writes.
let openedCount = 0;
const open = async (scenario, { mod, configuration = "mod", mode = "manual", args = [], set = {}, prefix, executable, directory, started = true } = {}) => {
  const session = randomUUID();
  const states = path.join(root, "states", `${openedCount += 1}`);
  mkdirSync(states, { recursive: true });
  const variables = { ...env, CLAUDE_CONFIG_DIR: configurations[configuration] ?? configuration, SPIKE_STATES: states, ...(mod ? { SPIKE_MOD: mod } : {}), ...set };
  for (const key of Object.keys(variables)) if (variables[key] === undefined) delete variables[key];
  const client = terminal(["--session-id", session, "--permission-mode", mode, "--model", "fixture-model", ...args], variables, executable, prefix, directory);
  if (started) {
    await waitFor(() => hooks.some((hook) => hook.session === session && hook.event === "SessionStart"), `${scenario} SessionStart`);
    await delay(3000);
  }
  return { scenario, session, client, states, asks: [], env: variables };
};
const heard = (states) => readdirSync(states).filter((name) => name.endsWith(".json")).flatMap((name) => { try { return [JSON.parse(readFileSync(path.join(states, name), "utf8"))]; } catch { return []; } })
  .sort((left, right) => left.at - right.at || left.order - right.order);
// What the runner did to one session, beside what its mod heard.
const settle = (opened, extra = {}) => trace("session", { scenario: opened.scenario, session: opened.session, load: os.loadavg()[0], ...extra, asks: opened.asks,
  heard: heard(opened.states).map(({ instance, order, ...entry }) => ({ ...entry, instance, order })) });
const submit = async (opened, label) => {
  opened.client.key(`SPIKE:${label}`);
  await delay(300);
  return opened.client.key("\r");
};
const stamp = (mark, end) => { const file = path.join(marks, `${mark}.${end}`); const text = existsSync(file) ? readFileSync(file, "utf8").trim() : ""; return text ? Number(text) : null; };
const asked = (mark) => hooks.find((hook) => hook.event === "PermissionRequest" && hook.mark === mark);
const PROMPT = /proceed\?.*?1\. ?Yes/;
const keyFor = (answer, screen) => answer === "escaped" ? "\u001b" : answer === "denied" ? [...screen.matchAll(/(\d)\. ?No\b/g)].at(-1)?.[1] : "1";
// Answer the prompt that asks for `mark`, `hold` ms after it was drawn. A key
// the prompt did not take is typed again, and every try is kept.
const answer = async (opened, mark, how = "answered", hold = 1500, { taken = () => stamp(mark, "start"), retry = 5000 } = {}) => {
  const { client } = opened;
  const hook = await waitFor(() => asked(mark), `${mark} asked`, 90000);
  let drawnAt = null;
  try { await waitFor(() => PROMPT.test(client.screen(client.from)), `${mark} drawn`, 3000); drawnAt = Date.now(); } catch {}
  await delay(hold);
  const keys = [];
  const before = client.screen(client.from);
  for (let index = 0; index < 5; index += 1) {
    keys.push(client.key(keyFor(how, before) ?? "3"));
    try { await waitFor(how === "answered" ? taken : () => !PROMPT.test(client.screen(client.from)), `${mark} taken`, retry); break; } catch {}
  }
  const entry = { mark, answer: how, agent: hook.agent, servedAt: served[mark] ?? null, hookAt: hook.at, drawnAt, keys, startedAt: null, endedAt: null };
  opened.asks.push(entry);
  return entry;
};
const finish = (opened) => { for (const entry of opened.asks) { entry.startedAt = stamp(entry.mark, "start"); entry.endedAt = stamp(entry.mark, "end"); } };
const quiet = (opened, status = "idle", timeout = 20000) => waitFor(() => heard(opened.states).filter((entry) => entry.event === "state").at(-1)?.status === status, `${opened.scenario} ${status}`, timeout).catch(() => null);

// Answer every prompt of `SESSIONS` sessions of one scenario, in whatever order
// they are drawn: the command that starts says which prompt the key answered.
const SESSIONS = Number(process.env.SPIKE_SESSIONS ?? 5);
const answering = async (sequence, sets, hold = 1200, { scenario = sequence, every = 1000, silent = false, ...options } = {}) => {
  for (let index = 1; index <= SESSIONS; index += 1) {
    const opened = await open(scenario, options);
    const tag = `${scenario.replaceAll("-", "")}${index}`;
    const waiting = new Set(sets(tag).flatMap(([name, count]) => times(count, (n) => `${name}-${n}`)));
    await submit(opened, `${sequence}-${tag}`);
    const began = Date.now();
    let pressed = 0;
    while (waiting.size && Date.now() - began < 240000) {
      const ready = [...waiting].filter((mark) => asked(mark));
      const taken = ready.filter((mark) => stamp(mark, "start"));
      for (const mark of taken) {
        waiting.delete(mark);
        const hook = asked(mark);
        opened.asks.push({ mark, answer: "answered", agent: hook.agent, servedAt: served[mark] ?? null, hookAt: hook.at, drawnAt: opened.drawn ?? null, keys: opened.keys ?? [] });
        opened.keys = [];
      }
      const screen = opened.client.screen(opened.client.from);
      // A prompt that takes another's place redraws only what differs, so one a
      // hook reported a while ago counts as open without having been seen drawn.
      const open = ready.filter((mark) => !taken.includes(mark));
      const seen = PROMPT.test(screen);
      if (!silent && open.length && (seen || open.some((mark) => Date.now() - asked(mark).at > 2000)) && Date.now() - pressed > every) {
        opened.drawn = seen ? Date.now() : null;
        await delay(hold);
        pressed = opened.client.key("1");
        (opened.keys ??= []).push(pressed);
      } else await delay(20);
    }
    await delay(2000);
    finish(opened);
    settle(opened, { unanswered: [...waiting] });
    await opened.client.close();
  }
};

// Ten asks in one session, each answered soon after it is drawn.
const timed = async (scenario, index, { linger = 0, ...options }) => {
  const opened = await open(scenario, options);
  const tag = `${scenario.replaceAll("-", "")}${index}`;
  await submit(opened, `asks-${tag}`);
  for (let n = 1; n <= ASKS; n += 1) await answer(opened, `${tag}-${n}`, "answered", 300);
  await delay(4000);
  // Whether a mod that stopped hearing hears a later prompt.
  if (linger) {
    await delay(linger);
    await submit(opened, `quick-${tag}-later`);
    await answer(opened, `${tag}-later`);
    await delay(4000);
  }
  finish(opened);
  // Every process under the terminal, and the memory that is its share. A mod's
  // own process may not carry the session's variables, so go by its parent.
  const family = [opened.client.child.pid];
  const parents = readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => { try { return [[Number(name), Number(readFileSync(`/proc/${name}/stat`, "utf8").split(") ").at(-1).split(" ")[1])]]; } catch { return []; } });
  for (const pid of family) family.push(...parents.filter(([, parent]) => parent === pid).map(([child]) => child));
  const processes = family.flatMap((pid) => { try { return [{ comm: readFileSync(`/proc/${pid}/comm`, "utf8").trim(), kB: Number(readFileSync(`/proc/${pid}/smaps_rollup`, "utf8").match(/^Pss:\s+(\d+)/m)[1]) }]; } catch { return []; } });
  const told = opened.client.screen().match(/[^●⎿❯]*state-observer[^●⎿❯]*/g) ?? [];
  settle(opened, options.mod ? { told: [...new Set(told.map((line) => line.trim().slice(0, 200)))] } : { processes });
  await opened.client.close();
  return opened;
};
const slash = async (opened, text) => {
  opened.client.key(text);
  await delay(800);
  return opened.client.key("\r");
};
const sessionProcesses = (opened) => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`SPIKE_STATES=${opened.states}\0`) && path.basename(readFileSync(`/proc/${name}/cmdline`, "utf8").split("\0")[0]) === "claude" ? [describe(Number(name))] : []; } catch { return []; }
});
const headless = async (scenario, args) => {
  const states = path.join(root, "states", `${openedCount += 1}`);
  mkdirSync(states, { recursive: true });
  const { exit, stderr } = await run(launcher, [...args, "--permission-mode", "manual", "--model", "fixture-model"], { env: { ...env, SPIKE_STATES: states }, timeout: 60000 });
  settle({ scenario, session: null, states, asks: [] }, { exit, said: stderr.trim().slice(0, 300) });
};
// A client that answers over stdio, as the Agent SDK does.
const stdio = async (scenario, mark) => {
  const states = path.join(root, "states", `${openedCount += 1}`);
  mkdirSync(states, { recursive: true });
  const child = spawn(launcher, ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--permission-prompt-tool", "stdio", "--permission-mode", "manual", "--model", "fixture-model"], { cwd: fixture, env: { ...env, SPIKE_STATES: states }, stdio: ["pipe", "pipe", "ignore"] });
  let output = "";
  child.stdout.on("data", (chunk) => { output += chunk; });
  const send = (message) => child.stdin.write(JSON.stringify(message) + "\n");
  send({ type: "user", message: { role: "user", content: [{ type: "text", text: `SPIKE:ask-${mark}` }] } });
  const request = await waitFor(() => output.split("\n").map((line) => { try { return JSON.parse(line); } catch { return null; } }).find((message) => message?.type === "control_request" && message.request?.subtype === "can_use_tool"), `${mark} requested`, 30000);
  const drawnAt = Date.now();
  await delay(3000);
  const at = Date.now();
  send({ type: "control_response", response: { subtype: "success", request_id: request.request_id, response: { behavior: "allow", updatedInput: request.request.input } } });
  await waitFor(() => stamp(mark, "end"), `${mark} end`, 30000);
  await delay(2000);
  child.stdin.end();
  await Promise.race([once(child, "exit"), delay(10000)]);
  const opened = { scenario, session: null, states, asks: [{ mark, answer: "answered", agent: null, servedAt: served[mark] ?? null, hookAt: asked(mark)?.at ?? null, drawnAt, keys: [at] }] };
  finish(opened);
  settle(opened);
};
const count = (list) => list.reduce((tally, item) => ({ ...tally, [item]: (tally[item] ?? 0) + 1 }), {});
// Calls that changed a file, reached an address or started a program.
const effects = (text) => {
  const pending = new Map();
  const found = { wrote: [], refused: [], connected: [], started: [] };
  for (const line of text.split("\n")) {
    const [, pid, part] = line.match(/^(\d+)\s+(.*)$/) ?? [];
    if (!part) continue;
    const unfinished = part.match(/^(.*?)\s*<unfinished \.\.\.>$/);
    if (unfinished) { pending.set(pid, unfinished[1]); continue; }
    const resumed = part.match(/^<\.\.\. (\w+) resumed>(.*)$/);
    const call = resumed ? (pending.get(pid) ?? `${resumed[1]}(`) + resumed[2] : part;
    const failed = call.match(/= -1 (E\w+)/)?.[1];
    const quoted = [...call.matchAll(/"([^"]*)"/g)].map((match) => match[1].replace(/\d{6,}(\.[0-9a-f]+)?/g, "N").replace(/\.tmp\.\w+/, ".tmp.N"));
    const name = call.slice(0, call.indexOf("("));
    if (/^(mkdir|rmdir|unlink|rename|link|symlink|truncate|creat|(f?chmod|utimens|mkdir|unlink|rename|link|symlink)at2?)$/.test(name) || (/^open(at)?$/.test(name) && /O_WRONLY|O_RDWR|O_CREAT|O_TRUNC/.test(call))) (failed ? found.refused : found.wrote).push(`${name} ${quoted.join(" ")}${failed ? ` ${failed}` : ""}`);
    else if (name === "connect" && /htons/.test(call)) found.connected.push(`${call.match(/inet_addr\("([^"]+)"\)|inet_pton\(AF_INET6, "([^"]+)"/)?.slice(1).find(Boolean)}:${call.match(/htons\((\d+)\)/)[1]}`.replace(/:(?!53$|443$)\d+$/, ":other"));
    else if (/^execve/.test(name) && !failed) found.started.push([path.basename(quoted[0]), ...(/^\/proc\//.test(quoted[0]) ? quoted.slice(1, 5) : [])].join(" "));
  }
  return found;
};

const install = async () => {
  const told = [];
  for (const args of [["plugin", "marketplace", "add", path.join(root, "marketplace")], ["plugin", "install", "state-observer@fixture"]]) {
    const { exit, stdout, stderr } = await run(launcher, args);
    told.push({ command: args.slice(0, 3).join(" "), exit, said: `${stdout}${stderr}`.trim() });
  }
  trace("installed", { told });
};

const parts = {
  // Allow, deny and Esc, with a command long enough to tell its end apart.
  async answers() {
    const opened = await open("answers");
    for (const [how, count] of [["answered", 10], ["denied", 50], ["escaped", 50]]) for (let index = 1; index <= count; index += 1) {
      const mark = `${how}${index}`;
      await submit(opened, `ask-${mark}`);
      await answer(opened, mark, how);
      if (how === "answered") await waitFor(() => stamp(mark, "end"), `${mark} end`);
      await delay(1500);
    }
    finish(opened);
    settle(opened);
    await opened.client.close();
  },
  // Prompts beside other work: who holds the state while a Sub-agent runs.
  async "main-beside-child"() { await answering("main-beside-child", (tag) => [[tag, ASKS]]); },
  async "foreground-child"() { await answering("foreground-child", (tag) => [[tag, ASKS]]); },
  async "background-child"() { await answering("background-child", (tag) => [[tag, ASKS]]); },
  async "background-child-main-busy"() { await answering("background-child-main-busy", (tag) => [[tag, ASKS]]); },
  async "child-beside-child"() { await answering("child-beside-child", (tag) => [[tag, ASKS]]); },
  // Two prompts open or queued at once.
  async "main-and-child"() { await answering("main-and-child", (tag) => [[`${tag}a`, ASKS], [`${tag}b`, ASKS]]); },
  async "two-children"() { await answering("two-children", (tag) => [[`${tag}a`, ASKS], [`${tag}b`, ASKS]]); },
  async "two-calls"() { await answering("two-calls", (tag) => [[`${tag}a`, ASKS], [`${tag}b`, ASKS]]); },
  // A key pressed soon after the prompt is drawn, and a hook that answers first.
  async "at-once"() { await answering("asks", (tag) => [[tag, ASKS]], 100, { scenario: "at-once", every: 300 }); },
  async "answered-by-hook"() { await answering("asks", (tag) => [[tag, ASKS]], 0, { scenario: "answered-by-hook", silent: true, set: { SPIKE_DECIDE: "allow" } }); },
  // The other things a session waits for, each opened and then left.
  async waits() {
    for (const [what, mode, begin, shown] of [["question", "manual", (opened) => submit(opened, "question"), /Which fixture/], ["plan", "plan", (opened) => submit(opened, "plan"), /Exit plan mode\?/i],
      ["model", "manual", (opened) => slash(opened, "/model"), /Select model/i], ["config", "manual", (opened) => slash(opened, "/config"), /Auto-compact/i], ["help", "manual", (opened) => slash(opened, "/help"), /general|commands/i]]) {
      const opened = await open(`wait-${what}`, { mode });
      const began = await begin(opened);
      const drawn = await waitFor(() => shown.test(opened.client.screen(opened.client.from)), `${what} drawn`, 10000).then(Date.now, () => null);
      await delay(3000);
      const left = opened.client.key("\u001b");
      await delay(3000);
      const again = opened.client.key("\u001b");
      await delay(2000);
      settle(opened, { began, drawn, left, again });
      await opened.client.close();
    }
  },
  // What is heard last when a session ends, or another conversation takes over.
  async ends() {
    for (const how of ["SIGTERM", "SIGKILL", "SIGHUP"]) for (let index = 1; index <= 5; index += 1) {
      const opened = await open(`ends-${how}`);
      const mark = `ends${how.toLowerCase()}${index}`;
      await submit(opened, `quick-${mark}`);
      await waitFor(() => asked(mark), `${mark} asked`);
      await delay(1500);
      const pids = sessionProcesses(opened).map((entry) => entry.pid);
      const at = Date.now();
      for (const pid of pids) try { process.kill(pid, how); } catch {}
      await delay(3000);
      settle(opened, { ended: { how, at, processes: pids.length, remaining: sessionProcesses(opened).length } });
      await opened.client.close();
    }
    const opened = await open("ends-clear");
    await submit(opened, "quick-endsclear1");
    await answer(opened, "endsclear1");
    await delay(2000);
    const steps = [{ what: "clear", at: await slash(opened, "/clear") }];
    await delay(3000);
    await submit(opened, "quick-endsclear2");
    await answer(opened, "endsclear2");
    await delay(2000);
    steps.push({ what: "exit", at: await slash(opened, "/exit") });
    await delay(3000);
    finish(opened);
    settle(opened, { steps });
    // Resumed after its process was killed while a prompt was open.
    const killed = await open("ends-killed-then-resumed");
    await submit(killed, "quick-endsresume1");
    await waitFor(() => asked("endsresume1"), "endsresume1 asked");
    await delay(1500);
    for (const { pid } of sessionProcesses(killed)) process.kill(pid, "SIGKILL");
    await delay(1000);
    killed.client = terminal(["--resume", killed.session, "--permission-mode", "manual", "--model", "fixture-model"], killed.env);
    const resumed = Date.now();
    await delay(8000);
    settle(killed, { steps: [{ what: "resumed", at: resumed }] });
    await killed.client.close();
  },
  // A mod that loads, or loads again, while a prompt is open.
  async reload() {
    for (const [scenario, already, child] of [["reloaded-during-prompt", true, false], ["first-loaded-during-prompt", false, false], ["reloaded-during-child-prompt", true, true], ["first-loaded-during-child-prompt", false, true]]) {
      const mark = scenario.replaceAll("-", "");
      const copy = path.join(root, scenario);
      cpSync(plugin, copy, { recursive: true });
      const module = path.join(copy, "hooks", "register.js");
      const text = readFileSync(module, "utf8");
      if (!already) writeFileSync(module, "export function register() {}\n");
      const opened = await open(scenario, { configuration: "bare", args: ["--plugin-dir", copy] });
      await submit(opened, child ? `child-${mark}` : `ask-${mark}`);
      await waitFor(() => asked(mark), `${mark} asked`);
      await delay(3000);
      const at = Date.now();
      writeFileSync(module, `${text}\n// Written again.\n`);
      await delay(6000);
      await answer(opened, mark);
      await delay(8000);
      finish(opened);
      settle(opened, { steps: [{ what: "written", at }] });
      await opened.client.close();
      const types = path.join(copy, ".claude-plugin", "types");
      if (scenario === "reloaded-during-prompt" && existsSync(types)) {
        const declared = readdirSync(types, { recursive: true }).filter((name) => name.endsWith(".d.ts")).map((name) => readFileSync(path.join(types, name), "utf8")).join("\n");
        trace("declared", { waitingFor: [...new Set([...(declared.match(/waitingFor\?: '[^;]*/)?.[0] ?? "").matchAll(/'([^']+)'/g)].map((match) => match[1]))] });
      }
    }
  },
  // Where the mod loads and what it then hears.
  async places() {
    for (const [scenario, options] of [["terminal", {}], ["safe-mode", { args: ["--safe-mode"] }], ["older", { executable: launchers["claude-older"] }]]) {
      const opened = await open(`place-${scenario}`, { ...options, started: scenario !== "safe-mode" });
      if (scenario === "safe-mode") await delay(6000);
      const mark = `place${scenario.replace("-", "")}`;
      await submit(opened, `quick-${mark}`);
      if (scenario === "safe-mode") {
        await waitFor(() => PROMPT.test(opened.client.screen(opened.client.from)), "safe-mode prompt drawn", 20000).then(() => { opened.drawn = Date.now(); }, () => {});
        await delay(1500);
      } else await answer(opened, mark);
      await delay(2000);
      finish(opened);
      settle(opened, { drawn: opened.drawn ?? null });
      await opened.client.close();
    }
    const elsewhere = path.join(root, "untrusted");
    mkdirSync(elsewhere);
    const opened = await open("place-untrusted", { directory: elsewhere, started: false });
    const drawn = await waitFor(() => /trust/i.test(opened.client.screen()), "trust drawn", 20000).then(Date.now, () => null);
    await delay(4000);
    const before = heard(opened.states).length;
    opened.client.key("\u001b[B");
    await delay(500);
    const accepted = opened.client.key("\r");
    await delay(5000);
    settle(opened, { drawn, before, accepted });
    await opened.client.close();
    await headless("place-print", ["-p", "SPIKE:quick-placeprint"]);
    await headless("place-print-steady", ["-p", "SPIKE:steadyone"]);
    await stdio("place-stdio", "placestdio");
    const states = path.join(root, "states", `${openedCount += 1}`);
    mkdirSync(states, { recursive: true });
    const { exit } = await run(launcher, ["--bg", "--name", "placebg", "--permission-mode", "manual", "--model", "fixture-model", "SPIKE:quick-placebg"], { env: { ...env, SPIKE_STATES: states } });
    const hook = await waitFor(() => asked("placebg"), "placebg asked", 30000).catch(() => null);
    await delay(3000);
    const attached = { scenario: "place-background", session: hook?.session ?? null, states, asks: [], client: terminal(["attach", hook?.session.slice(0, 8)], env) };
    await answer(attached, "placebg").catch(() => {});
    await delay(3000);
    finish(attached);
    settle(attached, { exit });
    if (hook) await run(launcher, ["stop", hook.session.slice(0, 8)]);
  },
  // What a person sees when they install the mod inside a session.
  async installing() {
    const directory = path.join(root, "config-fresh");
    cpSync(configurations.bare, directory, { recursive: true });
    await run(launcher, ["plugin", "marketplace", "add", path.join(root, "marketplace")], { env: { ...env, CLAUDE_CONFIG_DIR: directory } });
    const opened = await open("installing", { configuration: directory });
    await slash(opened, "/plugin install state-observer@fixture");
    await delay(5000);
    const shown = [opened.client.screen(opened.client.from).slice(-1500)];
    opened.client.key("\r");
    await delay(5000);
    shown.push(opened.client.screen(opened.client.from).slice(-1500));
    settle(opened, { shown });
    await opened.client.close();
  },
  // Whether watching delays a prompt or its tool: with the mod and without it.
  async delay() {
    for (let index = 1; index <= SESSIONS; index += 1) for (const configuration of ["mod", "bare"]) await timed(`delay-${configuration}`, index, { configuration });
  },
  // A mod that fails, never answers, blocks its thread, or waits for a helper.
  async faults() {
    for (const mod of ["throw", "hang", "spin", "slow", "missing"]) await timed(`fault-${mod}`, 1, { mod, linger: 45000, args: ["--debug-file", path.join(root, `debug-${mod}.log`)] });
    for (const mod of ["throw", "hang", "spin", "slow", "missing"]) {
      const file = path.join(root, `debug-${mod}.log`);
      const lines = existsSync(file) ? readFileSync(file, "utf8").split("\n").filter((line) => /state-observer/.test(line) && /\[(ERROR|WARN)\]|unload|stopped/.test(line)).map((line) => line.replace(/^\S+Z?\s+/, "").slice(0, 300)) : [];
      trace("debug", { mod, lines: count(lines) });
    }
  },
  // How each call that could carry a state out performs, awaited and not.
  async carriers() {
    for (const mod of ["carry-fs", "carry-run", "carry-python", "carry-open", "race-fs", "race-run", "race-open"]) for (let index = 1; index <= 3; index += 1) {
      const opened = await timed(mod, index, { mod });
      const files = readdirSync(opened.states).filter((name) => name.startsWith("carried-")).sort();
      trace("carried", { mod, session: opened.session, states: heard(opened.states).filter((entry) => entry.event === "state").length, order: files.map((name) => readFileSync(path.join(opened.states, name), "utf8").trim().split("\n").map(Number)) });
    }
  },
  // What a session changes, reaches and starts, with the mod and without it.
  async effects() {
    const login = (expiresAt) => ({ claudeAiOauth: { accessToken: "sk-ant-oat01-fixture", refreshToken: "sk-ant-ort01-fixture", expiresAt, scopes: ["user:inference", "user:profile"], subscriptionType: "max" } });
    for (const expiry of ["valid", "expired"]) for (const configuration of ["mod", "bare"]) for (let index = 1; index <= 3; index += 1) {
      const directory = configurations[configuration];
      const credentials = path.join(directory, ".credentials.json");
      writeFileSync(credentials, JSON.stringify(login(expiry === "valid" ? Date.now() + 6 * 3600000 : Date.now() - 3600000)), { mode: 0o600 });
      const plain = JSON.parse(readFileSync(path.join(directory, "settings.json"), "utf8"));
      writeFileSync(path.join(directory, "settings.json"), JSON.stringify({ ...plain, env: {} }, null, 2));
      const log = path.join(root, "strace.txt");
      lookups = []; requests = [];
      const opened = await open(`effects-${expiry}-${configuration}`, { configuration, prefix: `strace -f -qq -s 300 -e trace=%file,%network,%process,kill,tgkill -o ${log}`, set: { ANTHROPIC_API_KEY: undefined } });
      const mark = `effects${expiry}${configuration}${index}`;
      await submit(opened, `quick-${mark}`);
      await answer(opened, mark).catch(() => {});
      await delay(3000);
      finish(opened);
      await opened.client.close();
      await delay(1000);
      const seen = effects(readFileSync(log, "utf8"));
      const login_ = [...seen.wrote, ...seen.refused].filter((entry) => /credentials|oauth/i.test(entry));
      settle(opened, { login: count(login_), modWrote: seen.wrote.filter((entry) => entry.includes(opened.states)).length, connected: count(seen.connected), started: count(seen.started), lookups: count(lookups), requests: count(requests) });
      writeFileSync(path.join(directory, "settings.json"), JSON.stringify(plain, null, 2));
      rmSync(credentials, { force: true });
    }
  },
  // What the shipped validator lists, and what managed settings refuse. The
  // launcher lays a private copy over /etc, so nothing outside is read or written.
  async permissions() {
    const { exit, stdout, stderr } = await run(launcher, ["plugin", "validate", plugin]);
    trace("validated", { exit, lines: `${stdout}${stderr}`.split("\n").map((line) => line.trim()).filter((line) => line.startsWith("❯ ./")) });
    const managed = "/etc/claude-code/managed-settings.json";
    if (!existsSync(path.dirname(managed))) { trace("managed.skipped"); return; }
    for (const [name, value] of Object.entries({
      none: {}, disableAllHooks: { disableAllHooks: true }, allowManagedHooksOnly: { allowManagedHooksOnly: true }, strictKnownMarketplaces: { strictKnownMarketplaces: [] },
      allowManagedModsOnly: { pluginConfigs: { "cc-plugin-sec-default@builtin": { options: { allowManagedModsOnly: true } } } },
    })) {
      writeFileSync(managed, JSON.stringify(value));
      const opened = await open(`managed-${name}`, { started: false });
      await delay(8000);
      await submit(opened, `quick-managed${name.toLowerCase()}`);
      const drawn = await waitFor(() => PROMPT.test(opened.client.screen(opened.client.from)), "managed prompt drawn", 20000).then(Date.now, () => null);
      await delay(1500);
      settle(opened, { drawn, managed: value });
      await opened.client.close();
      rmSync(managed);
    }
  },
};

const selected = Object.entries(parts).filter(([name]) => !chosen.length || chosen.includes(name));
try {
  await install();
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
  authority.closeAllConnections(); authority.close(); dns.close();
  rmSync(runtime, { recursive: true, force: true });
  console.log(`Metadata trace: ${tracePath}`);
}
