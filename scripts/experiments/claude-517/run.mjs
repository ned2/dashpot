// Background-command display run for Issue #517: what a Claude Code session's
// `Stop` lists in `background_tasks` while its `run_in_background` Bash
// commands run, whether the session a `/clear` or "Move to background and
// exit" starts goes on listing them, and what else ends or changes the wait: a
// `/compact`, an interrupted turn, and a command that is killed or that the
// person stops, with a `/compact` after it. Beside each step it
// records what Dashpot's hook record keeps and what `dashpot --json` shows.
// Drives a pinned Claude Code binary against a loopback Messages API fixture
// with an isolated configuration, outside every Dashpot Project of the user's.
// Every event `dashpot integrate claude-code` subscribes goes to this
// checkout's real publisher. The trace is metadata only, and the verifier
// checks it against the findings.
//
// Usage: node run.mjs <absolute claude binary> <version>
// SPIKE_SCENARIOS=<comma-separated names> runs a subset.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, spawnSync, execFileSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../claude-466/ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const shared = path.resolve(here, "..", "claude-466");
const checkout = path.resolve(here, "..", "..", "..");
const tmpParent = os.tmpdir();
assert(tmpParent !== "/tmp", "Set TMPDIR to a private directory: the trace scrubs its path");
const [binary, expectedVersion] = process.argv.slice(2);
assert(binary && path.isAbsolute(binary) && expectedVersion, "Pass the absolute path to the Claude Code binary and its version");
const selected = process.env.SPIKE_SCENARIOS?.split(",");

// A harness session above the runner would be the host Dashpot finds for any
// fixture process it does not recognise, so refuse to start below one.
const host = ancestry(process.ppid, 64, 1).find((entry) => entry.comm === "claude" || entry.comm.startsWith("codex") || entry.comm === "opencode"
  || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!host, `Run this outside every harness session (for example with \`setsid -f\`): pid ${host?.pid} is ${host?.comm}`);

const root = mkdtempSync(path.join(tmpParent, "dashpot-claude-517-"));
console.log(`Isolated fixture: ${root}`);
const fixture = path.join(root, "repository");
const gates = path.join(root, "gates");
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const retained = (text) => String(text).replaceAll(root, "$ROOT").replaceAll(tmpParent, "$TMPDIR").replaceAll(here, "$EXPERIMENT")
  .replaceAll(shared, "$SHARED").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "$HOME");
const trace = (kind, fields = {}) => {
  const record = { kind, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, retained(JSON.stringify(record)) + "\n");
  return record;
};
const venv = (name) => path.join(checkout, ".venv", "bin", name);
const python = venv("python");
const launcherDirectory = path.join(root, "bin");
mkdirSync(launcherDirectory);
const launcher = path.join(launcherDirectory, "claude");
symlinkSync(binary, launcher);

const home = path.join(root, "home");
const env = {
  PATH: `${launcherDirectory}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
  HOME: home,
  XDG_CONFIG_HOME: path.join(root, "config"),
  XDG_DATA_HOME: path.join(root, "data"),
  XDG_CACHE_HOME: path.join(root, "cache"),
  XDG_STATE_HOME: path.join(root, "state"),
  TMPDIR: path.join(root, "tmp"),
  CLAUDE_CONFIG_DIR: path.join(home, ".claude"),
  ANTHROPIC_API_KEY: "fixture-unused",
  DISABLE_AUTOUPDATER: "1",
  DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1",
  DISABLE_BUG_COMMAND: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
  TERM: "dumb",
  SPIKE_STOP_PID: String(process.pid),
  SPIKE_PUBLISHER: venv("dashpot-claude-code-hook"),
  SPIKE_GATES: gates,
};
for (const dir of [fixture, gates, env.HOME, env.XDG_CONFIG_HOME, env.XDG_DATA_HOME, env.XDG_CACHE_HOME,
  env.XDG_STATE_HOME, env.TMPDIR, env.CLAUDE_CONFIG_DIR]) mkdirSync(dir, { recursive: true });
const version = execFileSync(binary, ["--version"], { env, encoding: "utf8" }).trim();
assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);

mkdirSync(path.join(fixture, ".dashpot"), { recursive: true });
mkdirSync(path.join(fixture, "issues"), { recursive: true });
writeFileSync(path.join(fixture, "issues", ".keep"), "");
writeFileSync(path.join(fixture, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "Fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
const git = (...args) => execFileSync("git", ["-C", fixture, ...args], { env, stdio: "pipe" });
git("init", "--initial-branch=main");
git("add", ".");
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-m", "Disposable fixture");

const body = async (req) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  return raw ? JSON.parse(raw) : {};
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
const sink = await listen(async (req, res) => {
  const record = await body(req);
  trace(req.url === "/hook" ? "hook" : "command", record);
  res.end("{}");
});
env.SPIKE_SINK = sink.url;

// The subscriptions `dashpot integrate claude-code` installs, each publishing.
const integration = JSON.parse(execFileSync(python, ["-c",
  "import json; from dashpot.sessions.integrate import integration; c = integration('claude-code'); print(json.dumps({'events': c.events, 'matched': c.matched_events}))"],
  { encoding: "utf8", env: { ...env, PATH: "/usr/bin:/bin" } }));
const handler = { type: "command", command: `${process.execPath} ${path.join(shared, "hook.mjs")}`, timeout: 15 };
const subscriptions = {};
for (const event of integration.events) (subscriptions[event] ??= []).push({ hooks: [handler] });
for (const [event, matcher] of integration.matched) (subscriptions[event] ??= []).push({ matcher, hooks: [handler] });
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, "settings.json"), JSON.stringify({ hooks: subscriptions }, null, 2));
writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, ".claude.json"), JSON.stringify({
  hasCompletedOnboarding: true, theme: "dark", bypassPermissionsModeAccepted: true,
  customApiKeyResponses: { approved: [env.ANTHROPIC_API_KEY.slice(-20)], rejected: [] },
  projects: { [fixture]: { hasTrustDialogAccepted: true, allowedTools: [] } },
}, null, 2));

// The fixture model. A turn is named by the `SPIKE:<label>` in the latest user
// text; each tool result since then advances it by a step. Any other user text
// (a task notification, a compaction prompt) is answered with plain text.
const commandScript = path.join(shared, "command.mjs");
const held = (label, extra = {}) => ({ tool: "Bash", input: { command: `${process.execPath} ${commandScript} ${label} wait ${label}`, description: "Fixture step", ...extra } });
const backgrounded = (label) => held(label, { run_in_background: true });
const turns = {};
const texts = (content) => typeof content === "string" ? [content] : (content ?? []).filter((part) => part.type === "text").map((part) => part.text ?? "");
const hasResult = (message) => Array.isArray(message.content) && message.content.some((part) => part.type === "tool_result");
const model = await listen(async (req, res) => {
  const url = new URL(req.url, "http://fixture");
  const payload = await body(req);
  if (!url.pathname.endsWith("/messages")) {
    const counting = url.pathname.endsWith("/count_tokens");
    res.writeHead(counting ? 200 : 404, { "content-type": "application/json" });
    res.end(JSON.stringify(counting ? { input_tokens: 100 } : { type: "error", error: { type: "not_found_error", message: "fixture" } }));
    return;
  }
  const messages = payload.messages ?? [];
  const tools = payload.tools?.map((tool) => tool.name) ?? [];
  let trigger = -1;
  messages.forEach((message, index) => { if (message.role === "user" && texts(message.content).join("").trim()) trigger = index; });
  const text = trigger >= 0 ? texts(messages[trigger].content).join("\n") : "";
  const notice = text.includes("<task-notification>");
  const label = notice ? null : [...text.matchAll(/SPIKE:([a-z0-9-]+)/g)].at(-1)?.[1] ?? null;
  const done = messages.slice(trigger + 1).filter((message) => message.role === "user" && hasResult(message)).length;
  const step = turns[label]?.[done] ?? null;
  const call = step && tools.includes(step.tool) ? step : null;
  trace("model.request", { label, step: done, tool: call?.tool ?? null, notice, stream: Boolean(payload.stream) });
  const message = { id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model ?? "fixture", stop_sequence: null };
  if (!payload.stream) {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ ...message, content: [{ type: "text", text: "Fixture complete." }], stop_reason: "end_turn", usage: { input_tokens: 10, output_tokens: 4 } }));
    return;
  }
  const sse = (event, data) => res.write(`event: ${event}\ndata: ${JSON.stringify({ type: event, ...data })}\n\n`);
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  sse("message_start", { message: { ...message, content: [], stop_reason: null, usage: { input_tokens: 10, output_tokens: 1 } } });
  sse("content_block_start", { index: 0, content_block: call ? { type: "tool_use", id: `toolu_${records.length}`, name: call.tool, input: {} } : { type: "text", text: "" } });
  sse("content_block_delta", { index: 0, delta: call ? { type: "input_json_delta", partial_json: JSON.stringify(call.input) } : { type: "text_delta", text: "Fixture complete." } });
  sse("content_block_stop", { index: 0 });
  sse("message_delta", { delta: { stop_reason: call ? "tool_use" : "end_turn", stop_sequence: null }, usage: { output_tokens: 4 } });
  sse("message_stop", {});
  res.end();
});
env.ANTHROPIC_BASE_URL = model.url;

const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const found = predicate(); if (found) return found; await delay(100); }
  throw new Error(`Timed out: ${label}`);
};
// A wait that is itself the measurement records a timeout, not a failure.
const settle = async (predicate, label, timeout) => {
  try { await waitFor(predicate, label, timeout); trace("wait", { label, met: true }); return true; } catch { trace("wait", { label, met: false, timeout }); return false; }
};
const hookSince = (since, event, test = () => true) => records.slice(since).find((record) => record.kind === "hook" && record.event === event && test(record));
const command = (label, phase = "start") => records.find((record) => record.kind === "command" && record.label === label && record.phase === phase);
const running = (pid) => { try { return !/\) Z /.test(readFileSync(`/proc/${pid}/stat`, "utf8")); } catch { return false; } };
// Every process whose environment names this fixture, so no other Claude Code
// session is ever observed or signalled.
const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name)).flatMap((name) => {
  try { return readFileSync(`/proc/${name}/environ`, "utf8").includes(`SPIKE_GATES=${gates}`) ? [describe(Number(name))] : []; } catch { return []; }
});
// What Dashpot keeps and shows of every session now, and which of the
// scenario's commands still run.
const store = path.join(fixture, ".dashpot", "state", "sessions");
const probe = (scenario, label, commands) => {
  const kept = existsSync(store) ? readdirSync(store).filter((name) => name.endsWith(".json")).map((name) => readFileSync(path.join(store, name), "utf8"))
    .map((text) => { const { sessionId, event, state, backgroundCommands } = JSON.parse(text); return { session: sessionId, event, state, backgroundCommands: backgroundCommands ?? null, holdsCommandLine: text.includes(commandScript) }; }) : [];
  const ran = spawnSync(venv("dashpot"), ["--json"], { cwd: fixture, env, encoding: "utf8", timeout: 60000 });
  let shown;
  try { shown = JSON.parse(ran.stdout).agentRuns.map(({ processOrSession, state, backgroundCommands }) => ({ session: processOrSession.split(" ")[0], state, backgroundCommands })); } catch { shown = { status: ran.status, stderr: retained(ran.stderr ?? "").slice(-400) }; }
  return trace("probe", { scenario, label, commands: Object.fromEntries(commands.map((name) => [name, running(command(name)?.pid)])), kept, shown });
};

const stripAnsi = (text) => text.replace(/\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)/g, "").replace(/\u001b\[[0-9;?<=>]*[ -\/]*[@-~]/g, "").replace(/\u001b[()][0-9A-Za-z]|\u001b[=>78]/g, "");
// An interactive session on a pseudo-terminal, typed into as a person would.
const interactive = async (name) => {
  const since = records.length;
  const child = spawn("script", ["-qfec", [launcher, "--dangerously-skip-permissions", "--model", "fixture-model"].join(" "), "/dev/null"],
    { cwd: fixture, env: { ...env, TERM: "xterm-256color", COLUMNS: "120", LINES: "40" }, stdio: ["pipe", "pipe", "ignore"] });
  const client = { name, child, exited: false, output: "" };
  child.stdout.on("data", (chunk) => { client.output = (client.output + stripAnsi(String(chunk))).slice(-100000); });
  child.on("exit", () => { client.exited = true; });
  try { client.session = (await waitFor(() => hookSince(since, "SessionStart"), `${name} SessionStart`)).payload.session_id; } catch (error) { client.screen("start"); throw error; }
  finally { writeFileSync(path.join(root, `screen-${name}.txt`), client.output); }
  trace("client", { scenario: name, session: client.session });
  await delay(3000);
  client.key = async (text) => { child.stdin.write(text); await delay(700); };
  client.type = async (text) => { await client.key(text); child.stdin.write("\r"); };
  // The runner's own file, for a person to read when a step goes wrong.
  client.screen = (label) => writeFileSync(path.join(root, `screen-${name}-${label}.txt`), client.output.slice(-6000));
  client.turn = async (label, steps = []) => {
    turns[label] = steps;
    const from = records.length;
    trace("prompt", { scenario: name, label });
    await client.type(`SPIKE:${label}`);
    try { await waitFor(() => hookSince(from, "Stop"), `${label} Stop`, 90000); } catch (error) { client.screen("stuck"); throw error; }
    await delay(1000);
  };
  return client;
};
// The session's turn starts these commands in the background, and ends.
const begin = async (client, ...labels) => {
  await client.turn(`${client.name}-start`, labels.map(backgrounded));
  for (const label of labels) await waitFor(() => command(label), `${label} start`, 30000);
  await delay(500);
  probe(client.name, "waiting", labels);
};
// A command ends by its gate, or by `how`; whether its end wakes a session.
const end = async (scenario, label, after, commands, how = () => { trace("gate", { gate: label }); writeFileSync(path.join(gates, label), ""); }) => {
  const since = records.length;
  await how();
  await settle(() => hookSince(since, "UserPromptSubmit", (record) => record.prompt?.taskNotification), `${after} notification`, 20000);
  await settle(() => hookSince(since, "Stop"), `${after} Stop`, 20000);
  await delay(1000);
  probe(scenario, after, commands);
};
const compact = async (client) => {
  const since = records.length;
  await client.type("/compact");
  trace("action", { scenario: client.name, action: "/compact" });
  if (!await settle(() => hookSince(since, "SessionStart"), `${client.name} SessionStart`, 30000)) client.screen("compact");
  await delay(2000);
  probe(client.name, "compacted", [`${client.name}-one`]);
};
// The person stops the session's one command in Claude Code's list of tasks.
const stopInTasks = async (client) => {
  const only = `${client.name}-one`;
  await end(client.name, only, "stopped", [only], async () => {
    await client.type("/tasks");
    await delay(1500);
    client.screen("tasks");
    await client.key("x");
    trace("action", { scenario: client.name, action: "stopped in /tasks" });
    await settle(() => !running(command(only).pid), `${client.name} command gone`, 10000);
    client.screen("after-x");
    await client.key("\u001b");
  });
};
const close = async (client) => {
  await client.type("/exit");
  await delay(1500);
  if (!client.exited) client.child.stdin.write("\r");
  if (!await settle(() => client.exited, `${client.name} exit`, 15000)) client.screen("exit");
};
const claude = (...args) => {
  const ran = spawnSync(launcher, args, { cwd: fixture, env, encoding: "utf8", timeout: 30000 });
  trace("claude", { args, status: ran.status });
};

const scenarios = {
  // `/clear` starts another session while two commands run; a prompt there,
  // then each command's end.
  clear: async (p) => {
    const client = await interactive(p);
    const both = [`${p}-one`, `${p}-two`];
    await begin(client, ...both);
    const since = records.length;
    await client.type("/clear");
    trace("action", { scenario: p, action: "/clear" });
    await waitFor(() => hookSince(since, "SessionStart"), `${p} SessionStart`, 20000);
    await delay(2000);
    probe(p, "cleared", both);
    await client.turn(`${p}-next`);
    probe(p, "prompted", both);
    await end(p, both[0], "one ended", both);
    await end(p, both[1], "both ended", both);
    await close(client);
  },
  // "Move to background and exit" forks the session while two commands run.
  fork: async (p) => {
    const client = await interactive(p);
    const both = [`${p}-one`, `${p}-two`];
    await begin(client, ...both);
    const since = records.length;
    const shown = client.output.length;
    await client.type("/exit");
    trace("action", { scenario: p, action: "/exit" });
    await settle(() => /Move to background and exit/.test(client.output.slice(shown).replace(/\s+/g, " ")), `${p} dialog`, 15000);
    client.screen("dialog");
    await client.key("\u001b[B");
    client.child.stdin.write("\r");
    trace("action", { scenario: p, action: "Move to background and exit" });
    await settle(() => client.exited, `${p} exit`, 30000);
    await settle(() => hookSince(since, "SessionStart"), `${p} SessionStart`, 20000);
    await delay(3000);
    probe(p, "forked", both);
    await end(p, both[0], "one ended", both);
    await end(p, both[1], "both ended", both);
    claude("daemon", "stop", "--any");
  },
  // `/compact` in a session that waits on a command.
  compact: async (p) => {
    const client = await interactive(p);
    await begin(client, `${p}-one`);
    await compact(client);
    await end(p, `${p}-one`, "ended", [`${p}-one`]);
    await close(client);
  },
  // Esc cuts the next turn short while the command runs.
  interrupt: async (p) => {
    const client = await interactive(p);
    const labels = [`${p}-one`, `${p}-held`];
    await begin(client, labels[0]);
    turns[`${p}-next`] = [held(labels[1])];
    await client.type(`SPIKE:${p}-next`);
    await waitFor(() => command(labels[1]), `${labels[1]} start`, 30000);
    const since = records.length;
    await client.key("\u001b");
    trace("action", { scenario: p, action: "Esc" });
    await settle(() => hookSince(since, "Interrupt"), `${p} Interrupt`, 20000);
    await delay(2000);
    probe(p, "interrupted", labels);
    await end(p, labels[0], "ended", labels);
    await close(client);
  },
  // The command's process is killed from outside Claude Code.
  killed: async (p) => {
    const client = await interactive(p);
    await begin(client, `${p}-one`);
    await end(p, `${p}-one`, "killed", [`${p}-one`], () => { trace("action", { scenario: p, action: "SIGKILL" }); process.kill(command(`${p}-one`).pid, "SIGKILL"); });
    await close(client);
  },
  // The person stops the command in Claude Code's own list of tasks.
  stopped: async (p) => {
    const client = await interactive(p);
    await begin(client, `${p}-one`);
    await stopInTasks(client);
    await client.turn(`${p}-next`);
    probe(p, "prompted", [`${p}-one`]);
    await close(client);
  },
  // So stopped, and then a `/compact` before the session's next turn.
  "stopped-compact": async (p) => {
    const client = await interactive(p);
    await begin(client, `${p}-one`);
    await stopInTasks(client);
    await compact(client);
    await close(client);
  },
};

const sha = (file) => createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex");
const experiment = ["claude-517/run.mjs", "claude-466/hook.mjs", "claude-466/command.mjs", "claude-466/ancestry.mjs"].map((file) => `scripts/experiments/${file}`);
const sources = ["hook.py", "core/model.py", "sessions/agent_runs.py", "sessions/harnesses.py", "sessions/hook_publish.py", "sessions/hook_records.py", "sessions/hook_scan.py"].map((file) => `src/dashpot/${file}`);
try {
  trace("environment", { version, platform: os.platform(), arch: os.arch(), node: process.version, subscriptions: { events: integration.events, matched: integration.matched },
    scenarios: Object.keys(scenarios).filter((name) => !selected || selected.includes(name)),
    dashpotHead: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    experimentSHA256: Object.fromEntries(experiment.map((file) => [file, sha(file)])),
    sourceSHA256: Object.fromEntries(sources.map((file) => [file, sha(file)])) });
  for (const [name, run] of Object.entries(scenarios)) {
    if (selected && !selected.includes(name)) continue;
    trace("scenario", { name });
    try { await run(name); trace("scenario.end", { name, ok: true }); } catch (error) {
      trace("scenario.end", { name, ok: false, error: retained(String(error?.stack ?? error)).slice(0, 600) });
      console.log(`Scenario ${name} failed: ${error}`);
    }
    for (const entry of fixtureProcesses()) try { process.kill(entry.pid, "SIGKILL"); } catch {}
    await delay(1000);
  }
} finally {
  // Only a daemon of this isolated configuration is stopped, which removes its
  // own directory under /tmp/cc-daemon-<uid>/.
  claude("daemon", "stop", "--any");
  await delay(1000);
  for (const entry of fixtureProcesses()) try { process.kill(entry.pid, "SIGKILL"); } catch {}
  await delay(500);
  trace("cleanup", { remaining: fixtureProcesses().length });
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  console.log(`Metadata trace: ${tracePath}`);
  writeFileSync(path.join(root, "done"), "");
}
