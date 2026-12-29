// Queued-prompt run for Issue #879: drives a pinned Claude Code in terminals of
// its own against a loopback Messages API fixture, with an isolated
// configuration, its updater off, no login and Dashpot's own mod and hook
// publisher, in disposable Dashpot Projects. A second mod, `probe/`, writes what
// a mod hears. Each scenario queues a prompt while a turn works:
//
// - `own-turn`: during the turn's last answer, so it runs as a turn of its own.
// - `several`: two of them, during that answer.
// - `taken-in`: two of them, while the turn's command runs.
// - `interrupted`: as `own-turn`, with Esc while its own command runs.
// - `interrupted-at-once`: with Esc as its first request reaches the model.
// - `failed`: with an API error for its first request.
// - `behind-interrupt`, `behind-error`: behind a turn that Esc, or an API error,
//   then ends.
// - `behind-queued`: behind a queued prompt's own turn, that Esc then ends.
// - `after-goal`: while a goal keeps the turn before it going.
//
// The last, `announced`, queues none: a background command's end wakes the
// session, and `/compact` and `/btw` ask the model with no turn.
//
// The trace records each hook's and report's turn, when the publisher ran, the
// session's stored record after it, the probe's events, the model's requests
// and Dashpot's published view, metadata only.
//
//   setsid -f node run.mjs <absolute claude binary> [expected version] [dashpot bin dir]
//   node verify.mjs <trace.jsonl> [expected version] [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry } from "./ancestry.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const binary = process.argv[2];
assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Claude Code binary");
const expectedVersion = process.argv[3] ?? "2.1.358";
// Dashpot attributes a fixture process it does not recognise to the first
// harness process above it, so the runner refuses to start below one.
const harnessAbove = ancestry(process.ppid, 64, 1).find((entry) => entry.comm.startsWith("codex") || entry.comm === "claude"
  || entry.comm === "opencode" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!harnessAbove, `Run this outside every harness session (for example with \`setsid -f\`): pid ${harnessAbove?.pid} is ${harnessAbove?.comm}`);
const dashpotBin = path.resolve(process.argv[4] ?? path.join(checkout, ".venv", "bin"));
const dashpotCommand = path.join(dashpotBin, "dashpot");
const publisher = path.join(dashpotBin, "dashpot-claude-code-hook");
assert(existsSync(dashpotCommand) && existsSync(publisher), `Dashpot's commands are installed in ${dashpotBin}`);

const root = mkdtempSync(path.join("/var/tmp", "dashpot-879-claude-"));
console.log(`Isolated fixture: ${root}`);
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const clean = (text) => text.replaceAll(root, "$ROOT").replaceAll(checkout, "$CHECKOUT").replaceAll(os.homedir(), "~");
let scenario = null;
const trace = (kind, fields = {}) => {
  const record = { kind, scenario, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, clean(JSON.stringify(record)) + "\n");
  return record;
};
const waitFor = async (predicate, label, timeout = 60000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (predicate()) return; await delay(20); }
  throw new Error(`Timed out: ${scenario}: ${label}`);
};
const within = (kind, test = () => true) => records.filter((record) => record.kind === kind && record.scenario === scenario && test(record));

mkdirSync(path.join(root, "bin"));
symlinkSync(binary, path.join(root, "bin", "claude"));
const helper = path.join(root, "bin", "dashpot-claude-code-hook");
writeFileSync(helper, `#!/bin/sh\nexec ${process.execPath} ${path.join(here, "hook.mjs")}\n`);
chmodSync(helper, 0o755);
const listen = async (handler) => {
  const server = http.createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    try { await handler(req, res, raw ? JSON.parse(raw) : {}); } catch (error) { trace("server.error", { error: String(error?.stack ?? error) }); res.end(); }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return { server, url: `http://127.0.0.1:${server.address().port}` };
};
let project;
const stored = (session) => {
  const store = path.join(project, ".dashpot", "state", "sessions");
  for (const name of existsSync(store) ? readdirSync(store).filter((one) => one.endsWith(".json")) : []) {
    const record = JSON.parse(readFileSync(path.join(store, name), "utf8"));
    if (record.sessionId === session) return Object.fromEntries(["state", "event", "turnStartedAt", "reportedTurnId"].map((key) => [key, record[key] ?? null]));
  }
  return null;
};
const sink = await listen((req, res, body) => { trace("hook", { ...body, record: stored(body.payload.session_id) });  res.end("{}"); });
// What the probe heard, taken in as it writes it, each event once and in order.
let probed = null;
const takeIn = () => {
  if (!probed) return;
  for (;;) {
    const file = path.join(probed.directory, `${String(probed.next).padStart(5, "0")}.json`);
    let raw;
    try { raw = JSON.parse(readFileSync(file, "utf8")); } catch { return; }
    trace("mod", raw);
    probed.next += 1;
  }
};
const poll = setInterval(takeIn, 20);

// What each prompt asks the fixture model for, by the word it carries.
const text = (message) => typeof message.content === "string" ? message.content : (message.content ?? []).filter((part) => part.type === "text").map((part) => part.text).join("\n");
const model = await listen(async (req, res, payload) => {
  if (!req.url.includes("/messages")) { res.writeHead(404); res.end("{}"); return; }
  let block;
  if (payload.model === "fixture-evaluator") {
    // The small model also names the session, which is no verdict on a goal.
    const goal = JSON.stringify(payload).includes("The fixture is done.");
    const met = within("verdict").length > 0;
    if (goal) trace("verdict", { met });
    await delay(1000);
    block = { type: "text", text: goal ? JSON.stringify({ ok: met, reason: "fixture" }) : "Fixture" };
  } else {
    const last = payload.messages.findLast((message) => message.role === "user");
    const words = text(last);
    const prompts = [...new Set(words.match(/\bprompt-\w+/g) ?? [])];
    // The last prompt decides, unless its command has answered already.
    const asks = (what) => words.slice(words.lastIndexOf("prompt-")).includes(`fixture-${what}`);
    const answered = Array.isArray(last.content) && last.content.some((part) => part.type === "tool_result");
    const response = asks("error") ? "error" : !answered && (asks("command") || asks("background")) ? "tool" : "text";
    trace("model.request", { prompts, response });
    if (asks("late")) await delay(4000);
    if (response === "error") { res.writeHead(400, { "content-type": "application/json" }); res.end(JSON.stringify({ type: "error", error: { type: "invalid_request_error", message: "fixture" } })); return; }
    await delay(response === "tool" ? 1000 : 4000);
    block = response === "tool" ? { type: "tool_use", id: `tool_${records.length}`, name: "Bash", input: { command: `sleep ${asks("background") ? 6 : 8}`, description: "Wait", ...(asks("background") ? { run_in_background: true } : {}) } } : { type: "text", text: "Fixture." };
  }
  const usage = { input_tokens: 1, output_tokens: 1 };
  const message = { id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model };
  const stop = { stop_reason: block.type === "tool_use" ? "tool_use" : "end_turn", stop_sequence: null };
  if (!payload.stream) { res.writeHead(200, { "content-type": "application/json" }); res.end(JSON.stringify({ ...message, content: [block], ...stop, usage })); return; }
  res.writeHead(200, { "content-type": "text/event-stream" });
  const send = (type, fields = {}) => res.write(`event: ${type}\ndata: ${JSON.stringify({ type, ...fields })}\n\n`);
  send("message_start", { message: { ...message, content: [], stop_reason: null, stop_sequence: null, usage } });
  send("content_block_start", { index: 0, content_block: block.type === "text" ? { type: "text", text: "" } : { ...block, input: {} } });
  send("content_block_delta", { index: 0, delta: block.type === "text" ? { type: "text_delta", text: block.text } : { type: "input_json_delta", partial_json: JSON.stringify(block.input) } });
  send("content_block_stop", { index: 0 });
  send("message_delta", { delta: stop, usage });
  send("message_stop");
  res.end();
});

const hookEvents = ["SessionStart", "UserPromptSubmit", "Stop", "Interrupt", "StopFailure", "SubagentStart", "SubagentStop", "SessionEnd"];
const modSource = "src/dashpot/plugins/claude-code";
const modFiles = ["src/dashpot/plugins/claude-code/hooks/register.js", "src/dashpot/plugins/claude-code/hooks/hooks.json", "src/dashpot/plugins/claude-code/.claude-plugin/plugin.json"];
// Named from `scripts/experiments`, where the suite looks for them.
const probeFiles = ["claude-879/probe/hooks/register.js", "claude-879/probe/hooks/hooks.json", "claude-879/probe/.claude-plugin/plugin.json"]
  .map((file) => file.slice("claude-879/".length));
// One Project, home and configuration a scenario, so nothing carries over.
const prepare = (name) => {
  scenario = name;
  const base = path.join(root, name);
  project = path.join(base, "repository");
  const env = { PATH: `${path.join(root, "bin")}:${path.dirname(process.execPath)}:/usr/bin:/bin`, TERM: "xterm-256color",
    ANTHROPIC_API_KEY: "fixture-unused", ANTHROPIC_BASE_URL: model.url, ANTHROPIC_DEFAULT_HAIKU_MODEL: "fixture-evaluator",
    DISABLE_AUTOUPDATER: "1", DISABLE_TELEMETRY: "1", DISABLE_ERROR_REPORTING: "1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
    SPIKE_PUBLISHER: publisher, SPIKE_SINK: sink.url };
  for (const [variable, directory] of Object.entries({ HOME: "home", XDG_CONFIG_HOME: "config", XDG_DATA_HOME: "data", XDG_CACHE_HOME: "cache", XDG_STATE_HOME: "state", TMPDIR: "tmp", CLAUDE_CONFIG_DIR: "claude" })) {
    env[variable] = path.join(base, directory);
    mkdirSync(env[variable], { recursive: true });
  }
  mkdirSync(path.join(project, "issues"), { recursive: true });
  execFileSync("git", ["init", "-q", "--initial-branch=main", project], { env });
  const initialized = spawnSync(dashpotCommand, ["init", "--markdown", "issues"], { cwd: project, env, encoding: "utf8", timeout: 60000 });
  assert.equal(initialized.status, 0, `dashpot init: ${initialized.stderr}`);
  const handler = [{ hooks: [{ type: "command", command: helper }] }];
  writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, "settings.json"), JSON.stringify({ hooks: Object.fromEntries(hookEvents.map((event) => [event, handler])) }));
  writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, ".claude.json"), JSON.stringify({ hasCompletedOnboarding: true, theme: "dark", bypassPermissionsModeAccepted: true,
    customApiKeyResponses: { approved: ["fixture-unused"], rejected: [] }, projects: { [project]: { hasTrustDialogAccepted: true } } }));
  for (const file of modFiles) {
    const target = path.join(env.CLAUDE_CONFIG_DIR, "skills", "dashpot-mod", path.relative(modSource, file));
    mkdirSync(path.dirname(target), { recursive: true });
    writeFileSync(target, readFileSync(path.join(checkout, file), "utf8").replace('"__DASHPOT_CLAUDE_CODE_HELPER__"', JSON.stringify(helper)));
  }
  for (const file of probeFiles) {
    const target = path.join(env.CLAUDE_CONFIG_DIR, "skills", "probe-879", path.relative("probe", file));
    mkdirSync(path.dirname(target), { recursive: true });
    writeFileSync(target, readFileSync(path.join(here, file), "utf8").replace("__SPIKE_HEARD__", path.join(base, "heard")));
  }
  mkdirSync(path.join(base, "heard"));
  probed = { directory: path.join(base, "heard"), next: 1 };
  return env;
};
const view = (env, label) => {
  const ran = spawnSync(dashpotCommand, ["--compact-json"], { cwd: project, env, encoding: "utf8", timeout: 60000 });
  return trace("dashpot.view", { label, status: ran.status, states: (JSON.parse(ran.stdout).agentRuns ?? []).map(({ state }) => state) });
};
const reported = (event) => within("hook", (record) => record.event === event);
const heard = (event, phase = "begins") => within("mod", (record) => record.event === event && record.phase === phase && !record.agentId);
const requests = () => within("model.request").length;
const asked = (prompt) => within("model.request", (record) => record.prompts.includes(prompt)).length;
const children = [];
const common = ["--dangerously-skip-permissions", "--model", "fixture-model"];
const scripts = ["ancestry.mjs", "hook.mjs", "run.mjs", "terminal.py", "verify.mjs", ...probeFiles];
const modules = [...modFiles, "src/dashpot/hook.py", "src/dashpot/sessions/hook_publish.py", "src/dashpot/sessions/hook_records.py", "src/dashpot/sessions/turn_reports.py"];
const run = async (name, body) => {
  const env = prepare(name);
  const claude = spawn("/usr/bin/python3", [path.join(here, "terminal.py"), "claude", ...common], { cwd: project, env, stdio: ["pipe", "pipe", "ignore"] });
  children.push(claude);
  claude.stdout.on("data", (chunk) => appendFileSync(path.join(root, name, "screen"), chunk));
  const type = async (prompt) => { trace("typed", { prompt }); claude.stdin.write(prompt); await delay(600); claude.stdin.write("\r"); };
  const escape = () => { trace("escape"); claude.stdin.write("\x1b"); };
  await waitFor(() => reported("SessionStart").length === 1, "the terminal starts");
  await delay(3000);
  await body({ type, escape, view: (label) => view(env, label) });
  await delay(2000);
  view(env, "at the end");
  claude.kill("SIGTERM");
  await Promise.race([once(claude, "exit"), delay(10000)]);
  takeIn();
};
try {
  const version = execFileSync(binary, ["--version"], { env: { ...prepare("version"), SPIKE_SINK: "" }, encoding: "utf8" }).trim();
  scenario = null;
  assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);
  trace("environment", { version, expectedVersion, platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version, binarySHA256: sha(binary),
    dashpot: { head: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim() }, hookEvents,
    sourceSHA256: Object.fromEntries([...scripts.map((file) => [file, path.join(here, file)]), ...modules.map((file) => [file, path.join(checkout, file)])].map(([name, file]) => [name, sha(file)])) });

  const turns = (count) => waitFor(() => heard("turn.complete").length >= count, `${count} turns end`);
  const first = () => waitFor(() => requests() === 1, "the first prompt reaches the model");
  const queued = (prompt) => waitFor(() => asked(prompt) > 0, "the queued prompt reaches the model");
  const command = (turn) => waitFor(() => heard("turn.step", "ends").length === turn, "the command runs");

  await run("own-turn", async ({ type, view }) => {
    await type("prompt-one");
    await first();
    await type("prompt-two");
    await queued("prompt-two");
    await delay(1500);
    view("during the queued prompt's turn");
    await turns(2);
  });
  await run("several", async ({ type, view }) => {
    await type("prompt-one");
    await first();
    await type("prompt-two");
    await type("prompt-three");
    await queued("prompt-three");
    await delay(1500);
    view("during the queued prompt's turn");
    await turns(2);
  });
  await run("taken-in", async ({ type }) => {
    await type("prompt-one fixture-command");
    await command(1);
    await delay(1000);
    await type("prompt-two");
    await type("prompt-three");
    await turns(1);
  });
  await run("interrupted", async ({ type, escape, view }) => {
    await type("prompt-one");
    await first();
    await type("prompt-two fixture-command");
    await command(2);
    await delay(1500);
    view("during the queued prompt's turn");
    escape();
    await turns(2);
  });
  await run("interrupted-at-once", async ({ type, escape }) => {
    await type("prompt-one");
    await first();
    await type("prompt-two");
    await queued("prompt-two");
    escape();
    await turns(2);
  });
  await run("failed", async ({ type }) => {
    await type("prompt-one");
    await first();
    await type("prompt-two fixture-error");
    await turns(2);
  });
  await run("behind-interrupt", async ({ type, escape, view }) => {
    await type("prompt-one fixture-command");
    await command(1);
    await delay(1000);
    await type("prompt-two");
    await delay(1000);
    escape();
    await queued("prompt-two");
    await delay(1500);
    view("during the queued prompt's turn");
    await turns(2);
  });
  await run("behind-error", async ({ type, view }) => {
    await type("prompt-one fixture-late fixture-error");
    await first();
    await type("prompt-two");
    await queued("prompt-two");
    await delay(1500);
    view("during the queued prompt's turn");
    await turns(2);
  });
  await run("behind-queued", async ({ type, escape, view }) => {
    await type("prompt-one");
    await first();
    await type("prompt-two fixture-command");
    await command(2);
    await delay(1000);
    await type("prompt-three");
    await delay(1000);
    escape();
    await queued("prompt-three");
    await delay(2000);
    view("during the queued prompt's turn");
    await turns(3);
  });
  await run("after-goal", async ({ type, view }) => {
    await type("prompt-one");
    await turns(1);
    await delay(500);
    await type("/goal The fixture is done.");
    await waitFor(() => heard("Stop", "ends").length === 2 && requests() === 3, "the goal's turn goes on");
    await type("prompt-two");
    await queued("prompt-two");
    await delay(1500);
    view("during the queued prompt's turn");
    await turns(3);
  });
  await run("announced", async ({ type }) => {
    await type("prompt-one fixture-background");
    // Its command ends once the turn is over, which wakes the session.
    await turns(2);
    await delay(500);
    await type("/compact");
    await waitFor(() => reported("SessionStart").length === 2, "the conversation is compacted");
    await delay(1000);
    await type("/btw prompt-aside");
    await queued("prompt-aside");
    await delay(5000);
  });
  scenario = null;
  trace("summary", { completed: true });
  console.log("All scenarios completed");
} finally {
  clearInterval(poll);
  for (const child of children) if (child.exitCode === null && child.signalCode === null) child.kill("SIGKILL");
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  console.log(`Metadata trace: ${tracePath}`);
}
