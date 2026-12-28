// The Issue #775 run: `Enter` on an OpenCode session, with the terminal plugin
// `dashpot integrate opencode` installs. It drives a pinned OpenCode in panes
// of a private tmux server against a loopback model fixture. Nothing reaches a
// hosted model, or the operator's OpenCode service, configuration, tmux server
// or credentials.
//
// The fixture is integrated by Dashpot's own installer (panes.py), first as an
// earlier Dashpot left it, with the server's plugin alone. At each step the
// run records what each pane's screen shows, the Displayed-Session Records on
// disk, and what `Enter` does on every session, pressed by Dashpot's own code
// for a dashboard in a pane of that tmux server.
//
//   node run.mjs <absolute OpenCode 2.6.7 binary> <checkout's Python>
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, chmodSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe } from "../codex-663/ancestry.mjs";
import { alive, delay, environmentOf, onTerminal, privateTmux, terminalOf } from "../session-terminal-770/panes.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const above = [];
for (let pid = process.ppid; pid > 1 && above.length < 64;) { try { const entry = describe(pid); above.push(entry); pid = entry.ppid; } catch { break; } }
const host = above.find((entry) => /^(claude|codex|opencode|opencode2|opencode\.exe)$/.test(entry.comm) || /\/claude\/versions\//.test(entry.cmdline));
assert(!host, `Run this outside every harness session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);
const [binary, python] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the OpenCode 2.6.7 binary");
assert(python && path.isAbsolute(python), "Pass the absolute path to the checkout's .venv/bin/python");

const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-opencode-775-"));
console.log(`Isolated fixture: ${root}`);
const project = path.join(root, "project");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const hostName = new RegExp(`\\b${os.hostname().replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "g");
const userName = new RegExp(`\\b${os.userInfo().username}\\b`, "g");
const retained = (text) => String(text).replaceAll(root, "$ROOT").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "~").replace(hostName, "<host>").replace(userName, "<user>");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const sources = ["src/dashpot/plugins/opencode-tui.js", "src/dashpot/sessions/displayed_sessions.py", "src/dashpot/sessions/session_panes.py", "src/dashpot/sessions/processes.py",
  "src/dashpot/sessions/harnesses.py", "src/dashpot/sessions/integrate/opencode_plugin.py", "scripts/experiments/opencode-775/run.mjs", "scripts/experiments/opencode-775/panes.py",
  "scripts/experiments/session-terminal-770/panes.mjs", "scripts/experiments/codex-663/ancestry.mjs"];
const sourceHashes = () => Object.fromEntries(sources.map((file) => [file, createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex")]));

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
  SPIKE_ROOT: root,
  PS1: "ready$ ",
};
const bin = path.join(env.HOME, ".opencode", "bin");
const configHome = path.join(env.XDG_CONFIG_HOME, "opencode");
for (const dir of [project, env.XDG_DATA_HOME, env.XDG_CACHE_HOME, env.XDG_STATE_HOME, env.TMPDIR, bin, configHome]) mkdirSync(dir, { recursive: true });
// The hook helper the server's plugin is bound to: it answers nothing.
mkdirSync(path.join(root, "bin"));
writeFileSync(path.join(root, "bin", "dashpot-opencode-hook"), "#!/bin/sh\nexit 0\n", { mode: 0o755 });
copyFileSync(binary, path.join(bin, "opencode"));
chmodSync(path.join(bin, "opencode"), 0o755);
symlinkSync(execFileSync("sh", ["-c", "command -v tmux"], { encoding: "utf8" }).trim(), path.join(bin, "tmux"));
env.PATH = `${bin}:${path.dirname(process.execPath)}:/usr/bin:/bin`;
process.env.PATH = env.PATH;
execFileSync("git", ["-C", project, "init", "-q", "--initial-branch=main"], { env });
writeFileSync(path.join(project, "README.md"), "Fixture.\n");
execFileSync("git", ["-C", project, "add", "."], { env });
execFileSync("git", ["-C", project, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "Fixture"], { env });
const version = execFileSync("opencode", ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, "opencode v2.6.7", `unexpected OpenCode version: ${version}`);

const model = http.createServer(async (req, res) => {
  for await (const chunk of req) void chunk;
  const chunk = (delta, finish = null) => res.write("data: " + JSON.stringify({ id: "fixture", object: "chat.completion.chunk", created: 1, model: "fixture", choices: [{ index: 0, delta, finish_reason: finish }] }) + "\n\n");
  res.writeHead(200, { "content-type": "text/event-stream" });
  chunk({ role: "assistant", content: "Fixture complete." });
  chunk({}, "stop");
  res.end("data: [DONE]\n\n");
});
model.listen(0, "127.0.0.1");
await once(model, "listening");
const probe = net.createServer().listen(0, "127.0.0.1");
await once(probe, "listening");
const servicePort = probe.address().port;
probe.close();
const password = randomUUID();
writeFileSync(path.join(configHome, "service.json"), JSON.stringify({ hostname: "127.0.0.1", port: servicePort, password }));
writeFileSync(path.join(configHome, "opencode.json"), JSON.stringify({
  model: "loop/fixture", update: "disable", share: "disabled", snapshots: false, lsp: false, formatter: false,
  providers: { loop: { name: "Loop", package: "aisdk:@ai-sdk/openai-compatible", settings: { baseURL: `http://127.0.0.1:${model.address().port}/v1`, apiKey: "fixture-unused" },
    models: { fixture: { name: "Fixture", capabilities: { tools: true, input: ["text"], output: ["text"] }, limit: { context: 128000, output: 4096 } } } } },
}));

const tmux = privateTmux(root, env);
const authorization = "Basic " + Buffer.from(`opencode:${password}`).toString("base64");
const request = async (method, route, data) => {
  const response = await fetch(`http://127.0.0.1:${servicePort}${route}`, { method, headers: { "content-type": "application/json", authorization }, body: data === undefined ? undefined : JSON.stringify(data), signal: AbortSignal.timeout(30000) });
  const raw = await response.text();
  let body = raw;
  try { body = JSON.parse(raw); } catch {}
  return { status: response.status, body };
};
const servicePid = () => { try { return JSON.parse(readFileSync(path.join(env.XDG_STATE_HOME, "opencode", "service.json"), "utf8")).pid ?? null; } catch { return null; } };
// Every process whose environment names the fixture's state directory.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && Number(name) !== process.pid && environmentOf(Number(name)).XDG_STATE_HOME === env.XDG_STATE_HOME)
  .map((name) => { try { return describe(Number(name)); } catch { return null; } }).filter(Boolean);
const privateServers = () => fixtureProcesses().filter((entry) => / serve --stdio/.test(entry.cmdline));
const waitFor = async (predicate, label, timeout = 45000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const value = await predicate(); if (value) return value; await delay(150); }
  for (const name of Object.keys(tmux.names)) trace("screen", { name, title: tmux.title(name), text: tmux.text(name).trimEnd().slice(-2500) });
  throw new Error(`Timed out: ${label}`);
};
const serves = /\sserve(\s|$)/;
// The client in front, or a stopped one when there is none.
const clientsOf = (name) => onTerminal(tmux.names[name].tty).filter((entry) => /^\S*opencode(\s|$)/.test(entry.args) && !serves.test(entry.args));
const clientOf = (name) => clientsOf(name).find((entry) => entry.foreground) ?? clientsOf(name)[0] ?? null;

const sessions = {};
// The server hosting each session: its Host Process.
const hosts = {};
const labelled = (text) => Object.entries(sessions).reduce((kept, [label, id]) => kept.replaceAll(id, `<${label}>`), text);
const displayed = path.join(env.XDG_STATE_HOME, "dashpot", "displayed-sessions");
const recordNames = () => { try { return readdirSync(displayed).toSorted(); } catch { return []; } };
const recordOf = (pid) => recordNames().find((name) => name.endsWith(`-${pid}.json`));
const dashpot = (action, input, extra = {}) => JSON.parse(execFileSync(python, ["-I", path.join(here, "panes.py"), action], { env: { ...env, ...extra }, input: JSON.stringify(input ?? null), encoding: "utf8", timeout: 60000 }));
let dashboard = null;
// Every session whose prompt is on a pane's screen while a client is in front:
// what the pane shows, said by neither the plugin nor Dashpot.
const onScreen = (name) => (clientOf(name)?.foreground ? Object.keys(sessions).filter((label) => new RegExp(`SPIKE:${label}\\b`).test(tmux.text(name))) : []);
// `first` is the session pressed before any other, for a step whose record is
// soon stale.
const snapshot = async (step, first) => {
  const labels = Object.keys(sessions).toSorted((a, b) => (b === first) - (a === first));
  const asked = Object.fromEntries(labels.map((label) => [label, [sessions[label], hosts[label] ?? servicePid()]]));
  // Read first: the dashboard's tmux client resizes each window it is shown.
  const panes = {};
  for (const [name, { id, tty }] of Object.entries(tmux.names)) {
    if (name === "dashboard") continue;
    const client = clientOf(name);
    panes[name] = { id, tty, shows: onScreen(name), client: client && { pid: client.pid, foreground: client.foreground, args: labelled(client.args) } };
  }
  const answers = JSON.parse(labelled(JSON.stringify(dashpot("show", asked, dashboard))));
  const enter = Object.fromEntries(labels.map((label) => [label, { pane: answers[label].shown && tmux.nameOf(answers[label].shown), reason: answers[label].reason }]));
  return trace("snapshot", { step, panes, enter, records: answers[labels[0]].records, hosts: Object.fromEntries(labels.map((label) => [label, { pid: hosts[label] ?? servicePid(), terminal: terminalOf(hosts[label] ?? servicePid()) }])) });
};
const settled = () => delay(2500);
const shellReady = (name) => waitFor(() => /ready\$ *$/.test(tmux.text(name).trimEnd()), `${name}'s shell`);
const start = async (name, ...args) => {
  if (!tmux.names[name]) tmux.open(name, project);
  await shellReady(name);
  await tmux.type(name, ["opencode", ...args].join(" "));
  await waitFor(() => clientOf(name)?.foreground, `${name}'s client`);
  await delay(4000);
};
const create = async (label, title) => {
  const made = await request("POST", "/api/session", { title, location: { directory: project }, model: { id: "fixture", providerID: "loop" } });
  assert.equal(made.status, 200, JSON.stringify(made.body));
  sessions[label] = (made.body.data ?? made.body).id;
  await request("POST", `/api/session/${sessions[label]}/prompt`, { text: `SPIKE:${label}` });
};
// The id of a session a terminal just made, as the service lists it: the one
// not known yet, so the plugin's record is never what names it.
const learn = async (label) => {
  const all = await request("GET", "/api/session");
  const known = new Set(Object.values(sessions));
  const found = (all.body.data ?? all.body).filter((entry) => !entry.parentID).map((entry) => entry.id).filter((id) => !known.has(id));
  assert.equal(found.length, 1, `one new session for ${label}`);
  [sessions[label]] = found;
};
// A first prompt, once the client has loaded the fixture's model: before that
// it would ask a hosted one, which the fixture cannot reach. The tab strip
// holds earlier answers, so only one below the prompt counts.
const ask = async (name, label) => {
  await waitFor(async () => {
    const text = tmux.text(name);
    // The release notes, which a new home screen shows once.
    if (/ok enter/.test(text)) { tmux.key(name, "Enter"); await delay(1000); return false; }
    return /Fixture Loop/.test(text);
  }, `${name}'s model`);
  await tmux.type(name, `SPIKE:${label}`);
  await waitFor(() => new RegExp(`SPIKE:${label}[\\s\\S]*Fixture complete`).test(tmux.text(name)), `${label}'s answer`);
};
// Shows another session through the client's own session list.
const choose = async (name, label, title) => {
  await tmux.type(name, "/sessions");
  await delay(1500);
  tmux.key(name, "-l", title);
  await delay(1500);
  tmux.key(name, "Enter");
  await waitFor(() => tmux.text(name).includes(`SPIKE:${label}`), `${name} to show ${label}`);
  await settled();
};
const end = async (name, signal) => {
  const client = clientOf(name);
  if (signal) process.kill(client.pid, signal); else { tmux.key(name, "C-c"); await delay(400); if (clientOf(name)) tmux.key(name, "C-c"); }
  await waitFor(() => !clientOf(name), `${name}'s end`);
  await delay(1000);
  if (signal) { await tmux.type(name, "stty sane; clear"); await delay(500); }
};

let failure = null;
try {
  trace("environment", { version, binarySHA256: createHash("sha256").update(readFileSync(binary)).digest("hex"), tmux: tmux.tmux("-V"), node: process.version, platform: `${os.platform()} ${os.arch()}`,
    dashpotHead: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(), sourceSHA256: sourceHashes() });
  // The isolation, before the first client or service starts: each directory
  // OpenCode says it would use is the fixture's, and no service is running.
  const paths = execFileSync("opencode", ["debug", "paths"], { env, encoding: "utf8", timeout: 20000 });
  const named = [...paths.matchAll(/(\/\S*)/g)].map((match) => match[1]);
  trace("isolation", { paths, service: servicePid() });
  assert(named.length > 3 && named.every((name) => name.startsWith(`${root}/`)), `OpenCode would leave the fixture: ${paths}`);
  assert.equal(servicePid(), null);

  // Integrated as an earlier Dashpot left it: the server's plugin alone.
  const terminalPlugin = path.join(configHome, "plugins", "dashpot-tui");
  trace("integrated", { how: "first", messages: dashpot("install") });
  rmSync(terminalPlugin, { recursive: true });
  execFileSync("opencode", ["service", "start"], { env, stdio: "pipe", timeout: 60000 });
  await waitFor(async () => { try { return (await request("GET", "/api/session")).status === 200; } catch { return false; } }, "the service");
  tmux.open("dashboard", project);
  const person = await tmux.attach("dashboard");
  dashboard = { TMUX: `${tmux.socket},${tmux.tmux("display-message", "-p", "#{pid}")},0`, TMUX_PANE: tmux.names.dashboard.id };

  await create("alpha", "First title");
  await create("beta", "Second title");
  await create("gamma", "Another title");
  await settled();
  await start("one", "--session", sessions.alpha);
  await snapshot("server-plugin-only");
  trace("integrated", { how: "upgrade", messages: dashpot("install") });
  await delay(5000);
  await snapshot("installed-while-running");
  const listed = await request("GET", `/api/plugin?location%5Bdirectory%5D=${encodeURIComponent(project)}`);
  trace("plugins", { status: listed.status, body: JSON.parse(retained(JSON.stringify(listed.body))), screen: tmux.text("one").trimEnd().split("\n").slice(-6) });

  // Two terminals on different sessions; then two on one, neither of them, and
  // then one of them, in the dashboard's own tmux session.
  await start("two", "--session", sessions.beta);
  await snapshot("two-terminals");
  await start("three", "--session", sessions.alpha);
  await snapshot("same-session-twice");
  const [id, tty] = tmux.tmux("new-window", "-d", "-P", "-F", "#{pane_id} #{pane_tty}", "-t", "=dashboard:", "-c", project, "bash", "--noprofile", "--norc").split(" ");
  tmux.names.beside = { id, tty };
  await start("beside", "--session", sessions.alpha);
  await snapshot("one-beside-the-dashboard");
  await end("beside");
  await end("three");
  await snapshot("exited");

  // A terminal that switches: the home screen, a new session, the list.
  await start("four", "--session", sessions.gamma);
  await snapshot("before-switch");
  await tmux.type("four", "/new");
  await settled();
  await snapshot("home-screen");
  await ask("four", "delta");
  await settled();
  await learn("delta");
  await snapshot("switched-to-new");
  await choose("four", "gamma", "Another title");
  await snapshot("switched-by-list");

  // Suspended: at once, while its record is still fresh, and later.
  const suspended = clientOf("two").pid;
  tmux.key("two", "C-z");
  await waitFor(() => !clientOf("two")?.foreground, "two's client to stop", 5000);
  await snapshot("suspended-at-once", "beta");
  await delay(3000);
  await snapshot("suspended", "beta");
  await tmux.type("two", "fg");
  await waitFor(() => clientOf("two")?.foreground, "two's client to continue");
  await settled();
  assert.equal(clientOf("two").pid, suspended);
  await snapshot("continued");

  // Killed: its record stays, until the next client starts and clears it.
  const killed = clientOf("two").pid;
  process.kill(killed, "SIGKILL");
  await waitFor(() => !alive(killed), "two's client to be gone", 5000);
  await snapshot("killed-at-once", "beta");
  await tmux.type("two", "stty sane; clear");
  await delay(3000);
  await snapshot("killed", "beta");
  trace("dead", { pid: killed, record: recordOf(killed) ?? null });
  await start("two", "--session", sessions.beta);
  await snapshot("restarted-after-kill");
  trace("dead", { pid: killed, record: recordOf(killed) ?? null });
  await end("two", "SIGTERM");
  await snapshot("terminated");
  await start("two", "--session", sessions.beta);
  await snapshot("before-pane-closed");
  tmux.tmux("kill-pane", "-t", tmux.names.two.id);
  delete tmux.names.two;
  await delay(1500);
  await snapshot("pane-closed");

  // A child session's view, which belongs to its root's Agent Session.
  const child = await request("POST", "/api/session", { title: "Child", parentID: sessions.beta });
  assert.equal(child.status, 200, JSON.stringify(child.body));
  sessions.child = (child.body.data ?? child.body).id;
  await request("POST", `/api/session/${sessions.child}/prompt`, { text: "SPIKE:child" });
  await settled();
  await start("three", "--session", sessions.child);
  await snapshot("child-session");
  await end("three");

  // A fresh record whose pid is now another live client in front: the start
  // time alone says that it is not the one recorded.
  const planted = path.join(displayed, `1-${clientOf("four").pid}.json`);
  const own = JSON.parse(readFileSync(path.join(displayed, recordOf(clientOf("four").pid)), "utf8"));
  writeFileSync(planted, JSON.stringify({ ...own, startedAt: "Thu Jan 1 00:00:00 2026", sessionId: sessions.beta, rootSessionId: sessions.beta }), { mode: 0o600 });
  await snapshot("reused-pid", "beta");
  rmSync(planted);

  // A switch that cannot be written: first the old record can be removed, and
  // then, in a directory where nothing can change, it stays and goes stale.
  const blocked = path.join(displayed, `.${recordOf(clientOf("four").pid)}.tmp`);
  mkdirSync(blocked);
  await choose("four", "delta", "Fixture complete");
  await snapshot("write-fails", "gamma");
  rmSync(blocked, { recursive: true });
  await settled();
  await snapshot("write-works-again");
  chmodSync(displayed, 0o500);
  await choose("four", "gamma", "Another title");
  await snapshot("write-and-removal-fail", "delta");
  chmodSync(displayed, 0o700);
  await settled();
  await snapshot("directory-writable-again");

  // Reloaded, and removed: no timer goes on writing a record.
  const reload = () => { const ran = spawnSync("opencode", ["reload"], { env, encoding: "utf8", timeout: 30000 }); return { status: ran.status, output: (ran.stdout + ran.stderr).slice(0, 500) }; };
  trace("reload", { when: "installed", ...reload() });
  await delay(5000);
  await snapshot("reloaded");
  const running = ["one", "four"].map((name) => clientOf(name).pid);
  trace("integrated", { how: "removed", messages: dashpot("remove") });
  await delay(5000);
  trace("removed", { when: "removed", clients: running.map(alive), records: recordNames() });
  trace("reload", { when: "removed", ...reload() });
  await delay(5000);
  trace("removed", { when: "reloaded", clients: running.map(alive), records: recordNames() });
  await delay(5000);
  await snapshot("removed");
  assert.deepEqual(["one", "four"].map((name) => clientOf(name).pid), running);
  trace("integrated", { how: "again", messages: dashpot("install") });
  await delay(5000);
  await snapshot("installed-again");
  await end("one");
  await end("four");

  // Standalone clients, each with a private server as its Host Process.
  const standalone = async (name, label) => {
    const before = new Set(privateServers().map((entry) => entry.pid));
    await start(name, "--standalone");
    await ask(name, label);
    await settled();
    await learn(label);
    const servers = privateServers().filter((entry) => !before.has(entry.pid));
    const client = clientOf(name);
    hosts[label] = servers[0]?.pid;
    trace("standalone", { label, client: client.pid, servers: servers.map((entry) => ({ pid: entry.pid, childOfClient: entry.ppid === client.pid, args: entry.cmdline })) });
  };
  const parentOf = (pid) => { try { return describe(pid).ppid; } catch { return null; } };
  await tmux.type("three", "clear");
  await standalone("three", "own");
  await snapshot("standalone-one");
  await standalone("one", "second");
  await snapshot("standalone-two");
  await tmux.type("three", "/new");
  await settled();
  await snapshot("standalone-home", "own");
  await ask("three", "later");
  await settled();
  await learn("later");
  hosts.later = hosts.own;
  await snapshot("standalone-switched", "own");
  trace("standalone", { label: "own", when: "switched", client: clientOf("three").pid, hostParent: parentOf(hosts.own) });
  await end("three");
  await delay(1500);
  await snapshot("standalone-exited");
  const gone = clientOf("one").pid;
  process.kill(gone, "SIGKILL");
  await waitFor(() => !alive(gone), "the standalone client to be gone", 5000);
  await snapshot("standalone-killed", "second");
  person.child.kill("SIGTERM");
} catch (error) {
  failure = error;
  trace("run.failed", { error: String(error?.stack ?? error).slice(0, 2000) });
} finally {
  tmux.stop();
  await delay(1000);
  const stopped = spawnSync("opencode", ["service", "stop"], { env, encoding: "utf8", timeout: 30000 });
  await delay(1000);
  // Only processes started with the fixture's own state directory.
  const left = fixtureProcesses();
  for (const entry of left) { try { process.kill(entry.pid, "SIGTERM"); } catch {} }
  await delay(1500);
  trace("stopped", { serviceStop: stopped.status, terminated: left.map((entry) => entry.comm), remaining: left.filter((entry) => alive(entry.pid)).length, sourceSHA256: sourceHashes() });
  model.closeAllConnections();
  model.close();
  // The copied release is large; the trace stays.
  rmSync(path.join(bin, "opencode"), { force: true });
}
console.log(failure ? `FAILED: ${failure.message}` : "Run complete");
console.log(`Trace: ${tracePath}`);
process.exit(failure ? 1 : 0);
