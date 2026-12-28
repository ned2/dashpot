// The isolated fixture of the Issue #776 runner: a pinned Codex CLI with its
// own home and managed daemon, a loopback Responses API model and a private
// tmux server, built as the codex-770 runner builds its own. Nothing reaches a
// hosted model, the operator's Codex home, daemon, tmux server or credentials.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync, spawnSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ancestry, describe } from "../codex-663/ancestry.mjs";
import { alive, delay, environmentOf, onTerminal, privateTmux } from "../session-terminal-770/panes.mjs";

export { alive, delay };
const here = path.dirname(fileURLToPath(import.meta.url));
export const checkout = path.resolve(here, "..", "..", "..");

export const buildFixture = async (binary, expectedVersion) => {
  assert(binary && path.isAbsolute(binary), "Pass the absolute path to the Codex binary");
  const harnessAbove = ancestry(process.ppid, 64, 1).find((entry) => entry.comm.startsWith("codex") || entry.comm === "claude"
    || entry.comm === "opencode" || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
  assert(!harnessAbove, `Run this outside every harness session (for example with \`setsid -f\`): pid ${harnessAbove?.pid} is ${harnessAbove?.comm}`);

  // Outside the system temporary directory, where Codex refuses its helpers.
  const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-codex-776-"));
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

  // The fixture model answers every request at once with `reply.text`, except
  // a prompt naming HOLD, held until released; ESCALATE, which asks to run a
  // command outside the sandbox (`reply.command`, never run) and so opens an
  // approval prompt; and STREAM,
  // which writes a line every 40 ms until released.
  const held = [];
  const release = (label) => { for (const one of held) if (!label || one.label === `SPIKE:${label}`) one.free(); };
  const reply = { text: "Fixture complete.", command: null };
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
    const label = /SPIKE:[a-z0-9-]+/i.exec(prompt)?.[0] ?? null;
    trace("model.request", { thread: payload.client_metadata?.thread_id ?? null, prompt: label });
    if (/HOLD/.test(prompt)) await new Promise((resolve) => { held.push({ label, free: resolve }); });
    res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
    const id = `resp_${records.length}`;
    const escalate = /ESCALATE/.test(prompt) && !answered && (payload.tools ?? []).find((tool) => tool.name === "exec_command");
    sse(res, { type: "response.created", response: { id } });
    let text = reply.text;
    if (/STREAM/.test(prompt)) {
      const item = { type: "message", role: "assistant", id: `msg_${id}`, content: [] };
      sse(res, { type: "response.output_item.added", output_index: 0, item });
      let going = true;
      held.push({ label, free: () => { going = false; } });
      text = "";
      for (let line = 1; going && !res.destroyed; line++) {
        const delta = `Line ${line} of a long fixture answer that keeps the screen moving.\n\n`;
        text += delta;
        sse(res, { type: "response.output_text.delta", item_id: item.id, output_index: 0, content_index: 0, delta });
        await delay(40);
      }
    }
    sse(res, { type: "response.output_item.done", item: escalate
      ? { type: "function_call", call_id: `call_${records.length}`, name: "exec_command", arguments: JSON.stringify({ cmd: reply.command ?? `touch ${path.join(root, "never-run")}`, sandbox_permissions: "require_escalated", justification: "Fixture approval" }) }
      : { type: "message", role: "assistant", id: `msg_${id}`, content: [{ type: "output_text", text }] } });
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
  // `tui` is a table of `[tui]` settings; an undefined one is left out.
  const configure = (tui = {}, trusted = [project]) => writeFileSync(path.join(env.CODEX_HOME, "config.toml"), `model = "fixture"
model_catalog_json = "${catalogPath}"
approval_policy = "on-request"
sandbox_mode = "workspace-write"
model_provider = "fixture"
check_for_update_on_startup = false

[tui]
${Object.entries(tui).filter(([, value]) => value !== undefined).map(([key, value]) => `${key} = ${JSON.stringify(value)}\n`).join("")}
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

${trusted.map((directory) => `[projects."${directory}"]\ntrust_level = "trusted"\n`).join("\n")}`);
  const settingsPath = path.join(env.CODEX_HOME, "app-server-daemon", "settings.json");
  mkdirSync(path.dirname(settingsPath), { recursive: true });
  writeFileSync(settingsPath, JSON.stringify({ updater: { autoUpdateEnabled: false } }));

  const tmux = privateTmux(root, env);
  // Every process whose environment names the fixture's CODEX_HOME.
  const fixtureProcesses = () => readdirSync("/proc").filter((name) => /^\d+$/.test(name) && environmentOf(Number(name)).CODEX_HOME === env.CODEX_HOME)
    .map((name) => { try { return describe(Number(name)); } catch { return null; } }).filter(Boolean);
  const waitFor = async (predicate, label, timeout = 60000) => {
    const end = Date.now() + timeout;
    while (Date.now() < end) { const value = await predicate(); if (value) return value; await delay(100); }
    for (const name of Object.keys(tmux.names)) trace("screen", { name, text: tmux.text(name).trimEnd().slice(-4000) });
    throw new Error(`Timed out: ${label}`);
  };
  // The client in front, or a stopped one when there is none.
  const clientsOf = (name) => onTerminal(tmux.names[name].tty).filter((entry) => /^\S*codex(\s|$)/.test(entry.args));
  const clientOf = (name) => clientsOf(name).find((entry) => entry.foreground) ?? clientsOf(name)[0] ?? null;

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
  const kill = async (name, signal = "SIGKILL") => {
    const { pid } = clientOf(name);
    process.kill(pid, signal);
    await waitFor(() => !alive(pid) || !clientsOf(name).some((entry) => entry.pid === pid), `${name}'s end by ${signal}`);
    await delay(700);
  };
  const composer = (name) => tmux.text(name).split("\n").findLast((line) => /^(?:.*│ *)?›/.test(line)) ?? "";
  const ready = (name) => waitFor(() => clientOf(name)?.foreground && composer(name), `${name}'s composer`);
  const open = (name, { cwd = project, width = 140, height = 45 } = {}) => {
    tmux.open(name, cwd);
    if (width !== 140 || height !== 45) tmux.tmux("resize-window", "-t", tmux.names[name].id, "-x", String(width), "-y", String(height));
  };
  const start = async (name, ...args) => {
    if (!tmux.names[name]) open(name);
    await shellReady(name);
    await tmux.type(name, ["codex", ...args].join(" "));
    await ready(name);
    await delay(1500);
  };
  // A composer still starting its thread, or completing a slash command, can
  // drop the first Enter; it is pressed again while the text is still there.
  const submit = async (name, line) => {
    const begin = line.slice(0, 12);
    tmux.key(name, "-l", line);
    await waitFor(() => composer(name).includes(begin), `${name}'s composer to hold ${line}`);
    for (let tries = 0; tries < 8; tries++) {
      tmux.key(name, "Enter");
      await delay(1000);
      if (!composer(name).includes(begin)) return;
    }
    throw new Error(`${name} never took ${line}`);
  };
  // Codex also asks the model to name a new conversation, on an ephemeral
  // thread; only a thread with a stored rollout is a conversation.
  const stored = (thread) => readdirSync(path.join(env.CODEX_HOME, "sessions"), { recursive: true }).some((file) => String(file).includes(thread));
  const threads = {};
  const prompt = async (name, label, text) => {
    const before = records.length;
    await submit(name, `SPIKE:${label} ${text}`);
    const request = await waitFor(() => records.slice(before).find((record) => record.kind === "model.request" && record.prompt === `SPIKE:${label}` && stored(record.thread)), `${label}'s model request`);
    threads[label] ??= request.thread;
    assert.equal(threads[label], request.thread, `${label} stayed on its thread`);
  };

  const stop = async () => {
    release();
    tmux.stop();
    await delay(500);
    const stopped = spawnSync("codex", ["app-server", "daemon", "stop"], { env, encoding: "utf8", timeout: 30000 });
    await delay(1000);
    // Only processes started with the fixture's own CODEX_HOME.
    const left = fixtureProcesses();
    for (const entry of left) { try { process.kill(entry.pid, "SIGTERM"); } catch {} }
    await delay(1000);
    model.closeAllConnections();
    model.close();
    return { daemonStop: stopped.status, terminated: left.map((entry) => entry.comm), remaining: left.filter((entry) => alive(entry.pid)).length };
  };
  const binarySHA256 = createHash("sha256").update(readFileSync(binary)).digest("hex");
  return { root, project, tracePath, records, trace, env, version, binarySHA256, reply, release, configure, tmux, waitFor, clientsOf, clientOf, shellReady, clean, suspend, kill, composer, ready, open, start, submit, prompt, threads, fixtureProcesses, stop };
};
