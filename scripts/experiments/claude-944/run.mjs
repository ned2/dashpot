// Isolated Claude Code experiment for Issue #944: whether a `PreToolUse` hook
// can refuse a sub-agent's `dashpot work` commands and leave the main session
// its own. Drives a pinned Claude Code binary against a loopback Messages API
// fixture, with an isolated configuration, its updater off, and a disposable
// Dashpot Project. Its parts:
//
// - `filters`: one handler per candidate `if` pattern, and one with none,
//   over command forms that change Issue work, mention that, or do neither.
// - `installed`: Dashpot's own integration, written by this checkout's
//   installer. A lead, its sub-agent and that one's own sub-agent, and a
//   session started with `--agent`, each run `dashpot work` commands.
// - `failing`: the same integration with a publisher that fails, prints no
//   JSON, or outlives its timeout.
// - `cost`: the publisher alone, timed on the inputs the hook runs for.
//
// The trace is metadata only and holds the fixture's own commands. The runner
// asserts only what it needs to go on; verify.mjs checks the claims.
//
//   TMPDIR=<private dir> setsid -f node run.mjs <absolute claude binary> [expected version]
//   node verify.mjs <trace.jsonl> [expected version] [--strict]
//
// SPIKE_ONLY=<comma-separated parts> runs a subset.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn, spawnSync, execFileSync } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, chmodSync, mkdirSync, mkdtempSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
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
const only = process.env.SPIKE_ONLY?.split(",");
const parts = ["filters", "installed", "failing", "cost"].filter((name) => !only || only.includes(name));
const tmpParent = os.tmpdir();
assert(tmpParent !== "/tmp", "Set TMPDIR to a private directory: the trace scrubs its path");
// Dashpot attributes a fixture process it does not recognise to the first
// harness process above it, so the runner refuses to start below one.
const harnessAbove = ancestry(process.ppid, 64, 1).find((entry) => /^(claude|codex|opencode)/.test(entry.comm) || /^\S*\/claude\/versions\/[^\s/]+(\s|$)/.test(entry.cmdline));
assert(!harnessAbove, `Run this outside every harness session (for example with \`setsid -f\`): pid ${harnessAbove?.pid} is ${harnessAbove?.comm}`);

const root = mkdtempSync(path.join(tmpParent, "dashpot-944-"));
console.log(`Isolated fixture: ${root}`);
const tracePath = path.join(root, "trace.jsonl");
const records = [];
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const scrubbed = [[root, "$ROOT"], [tmpParent, "$TMPDIR"], [here, "$EXPERIMENT"], [checkout, "$CHECKOUT"], [os.homedir(), "$HOME"]]
  .flatMap(([value, name]) => [[value, name], [value.replace(/[^A-Za-z0-9]/g, "-"), `${name}-SLUG`]]);
const clean = (text) => scrubbed.reduce((kept, [value, name]) => kept.replaceAll(value, name), text);
let part = null;
const trace = (kind, fields = {}) => {
  const record = { kind, part, ...fields, receipt: records.length + 1, receiptTime: Date.now() };
  records.push(record);
  appendFileSync(tracePath, clean(JSON.stringify(record)) + "\n");
  return record;
};
const waitFor = async (predicate, label, timeout = 120000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (predicate()) return; await delay(50); }
  throw new Error(`Timed out: ${part}: ${label}`);
};

const python = path.join(checkout, ".venv", "bin", "python");
const publisher = path.join(checkout, ".venv", "bin", "dashpot-claude-code-hook");
const dashpot = path.join(checkout, ".venv", "bin", "dashpot");
const bin = path.join(root, "bin");
mkdirSync(bin);
symlinkSync(binary, path.join(bin, "claude"));
symlinkSync(dashpot, path.join(bin, "dashpot"));
symlinkSync(execFileSync("sh", ["-c", "command -v uv"], { encoding: "utf8" }).trim(), path.join(bin, "uv"));
// Named as the publisher `integrate` binds, so its installer knows its handlers.
const wrapper = path.join(bin, "dashpot-claude-code-hook");
writeFileSync(wrapper, `#!/bin/sh\nexec ${process.execPath} ${path.join(here, "hook.mjs")} "$@"\n`);
chmodSync(wrapper, 0o755);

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
const sink = await listen((_, res, body) => { trace("hook", body); res.end("{}"); });

// The fixture model: the `SPIKE:<label>` that opens the latest prompt selects
// a fixed tool sequence, and the turn ends once every step has a result.
const bash = (command) => ({ tool: "Bash", input: { command, description: "Fixture step" } });
const delegate = (child, background = false) => ({ tool: "Agent", input: { description: `Fixture ${child}`, prompt: `SPIKE:${child}`, subagent_type: "general-purpose", run_in_background: background } });
const stop = "dashpot work stop";
// As Claude Code writes a message of several lines, with quotes of its own.
const message = `git log --grep "$(cat <<'EOF'\nIt said "never run \`${stop}\` yourself".\nEOF\n)"`;
// Each form's `changes` says whether running it would change Issue work.
const forms = [
  ["plain", stop, true],
  ["uv run", `uv run ${stop}`, true],
  ["uv run with an option", `uv run --no-project ${stop}`, true],
  ["absolute path", `${bin}/${stop}`, true],
  ["python -m", `${python} -m ${stop}`, true],
  ["after cd", `cd ${root} && ${stop}`, true],
  ["before a pipe", `${stop} | cat`, true],
  ["after a pipe", `true | ${stop}`, true],
  ["variable before", `FIXTURE=1 ${stop}`, true],
  ["env", `env FIXTURE=1 ${stop}`, true],
  ["timeout", `timeout 20 ${stop}`, true],
  ["redirected", `${stop} 2>&1 || true`, true],
  ["second line", `true\n${stop}`, true],
  ["in a subshell", `(${stop})`, true],
  ["in a substitution", `echo $(${stop})`, true],
  ["in a condition", `if true; then ${stop}; fi`, true],
  ["bash -c", `bash -c '${stop}'`, true],
  ["through a variable", `D=dashpot; $D work stop`, true],
  ["work show", "dashpot work show", false],
  ["another dashpot command", "dashpot worktree --help", false],
  ["echo of it", `echo '${stop}'`, false],
  ["grep for it", `grep -rn "${stop}" ${bin}/dashpot || true`, false],
  ["commit message", `git log --grep '${stop}'`, false],
  ["commit message in a heredoc", message, false],
  ["heredoc naming it", `cat <<'EOF'\n${stop}\nEOF`, false],
  ["heredoc", "cat <<'EOF'\nfixture\nEOF", false],
  ["simple", "true", false],
  ["pipeline", "ls . | wc -l", false],
  ["list", "true && ls . ; true", false],
  ["variable", 'echo "$HOME"', false],
  ["bare variable", "echo $HOME", false],
  ["substitution", "echo $(date)", false],
  ["backticks", "echo `date`", false],
  ["loop", "for name in a b; do echo $name; done", false],
  ["function", "f() { true; }; f", false],
];
const changing = ["start issue-2", "stop", "relocate .", "assign agent issue-2", "unassign agent", "forget-subagents session"];
const sequences = {
  "filters-main": forms.map(([, command]) => bash(command)),
  "lead-start": [bash("uv run dashpot work start issue-1"), bash("dashpot work show")],
  "lead-delegate": [delegate("child")],
  child: [bash(`uv run ${stop}`), bash(`cd ${root}/repository && uv run ${stop}`), ...changing.map((rest) => bash(`dashpot work ${rest}`)), bash("dashpot work show"),
    bash(`echo '${stop}'`), bash(`git log --grep '${stop}'`), bash(message), bash("true"), bash("echo $HOME"), delegate("grandchild")],
  grandchild: [bash(`uv run ${stop}`), bash(`dashpot work show && ${stop}`), bash("dashpot work show")],
  "lead-background": [delegate("background-child", true)],
  "background-child": [bash(`uv run ${stop}`), bash("dashpot work show")],
  "lead-stop": [bash("dashpot work show"), bash(`cd ${root}/repository && uv run ${stop}`), bash("dashpot work show")],
  "agent-session": [bash("uv run dashpot work start issue-2"), bash("dashpot work show"), bash(`uv run ${stop}`)],
  "failing-start": [bash("dashpot work start issue-3")],
  "failing-delegate": [delegate("failing-child")],
  "failing-child": [bash(stop)],
};
const text = (content) => typeof content === "string" ? content : (content ?? []).filter((item) => item.type === "text").map((item) => item.text ?? "").join("\n");
const model = await listen((req, res, payload) => {
  if (!req.url.includes("/messages")) { res.writeHead(404); res.end("{}"); return; }
  const tools = payload.tools?.map((tool) => tool.name) ?? [];
  let label = null;
  let trigger = -1;
  (payload.messages ?? []).forEach((message, index) => {
    const found = message.role === "user" && text(message.content).match(/SPIKE:([a-z-]+)/)?.[1];
    if (found && tools.length) { label = found; trigger = index; }
  });
  const results = (payload.messages ?? []).slice(trigger + 1).flatMap((message) => Array.isArray(message.content) ? message.content.filter((item) => item.type === "tool_result") : []);
  const step = (sequences[label] ?? [])[results.length];
  const last = results.at(-1);
  trace("model.request", { label, step: results.length, agent: req.headers["x-claude-code-agent-id"] ?? null, available: step ? tools.includes(step.tool) : null,
    // What the model is shown of the call before: a denial, or a command's output.
    result: last ? { toolUseId: last.tool_use_id, isError: Boolean(last.is_error), text: text(last.content).slice(0, 1500) } : undefined });
  const call = step && tools.includes(step.tool) ? { type: "tool_use", id: `toolu_${label.replaceAll("-", "_")}_${results.length}_${records.length}`, name: step.tool, input: step.input } : null;
  if (call) trace("call", { label, step: results.length, toolUseId: call.id, tool: step.tool, command: step.input.command });
  const block = call ?? { type: "text", text: "Fixture complete." };
  const usage = { input_tokens: 10, output_tokens: 4 };
  const message = { id: `msg_${records.length}`, type: "message", role: "assistant", model: payload.model ?? "fixture" };
  const stopped = { stop_reason: call ? "tool_use" : "end_turn", stop_sequence: null };
  if (!payload.stream) { res.writeHead(200, { "content-type": "application/json" }); res.end(JSON.stringify({ ...message, content: [block], ...stopped, usage })); return; }
  res.writeHead(200, { "content-type": "text/event-stream" });
  const send = (type, fields = {}) => res.write(`event: ${type}\ndata: ${JSON.stringify({ type, ...fields })}\n\n`);
  send("message_start", { message: { ...message, content: [], stop_reason: null, stop_sequence: null, usage } });
  send("content_block_start", { index: 0, content_block: call ? { ...call, input: {} } : { type: "text", text: "" } });
  send("content_block_delta", { index: 0, delta: call ? { type: "input_json_delta", partial_json: JSON.stringify(call.input) } : { type: "text_delta", text: block.text } });
  send("content_block_stop", { index: 0 });
  send("message_delta", { delta: stopped, usage });
  send("message_stop");
  res.end();
});

// One Project and configuration a part, so nothing carries over.
const project = path.join(root, "repository");
const prepare = (name) => {
  const base = path.join(root, name);
  const env = { PATH: `${bin}:${path.dirname(process.execPath)}:/usr/bin:/bin`, TERM: "dumb", UV_OFFLINE: "1", UV_PYTHON: python,
    ANTHROPIC_API_KEY: "fixture-unused", ANTHROPIC_BASE_URL: model.url, DISABLE_AUTOUPDATER: "1", DISABLE_TELEMETRY: "1", DISABLE_ERROR_REPORTING: "1",
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1", SPIKE_PUBLISHER: publisher, SPIKE_SINK: sink.url };
  for (const [variable, directory] of Object.entries({ HOME: "home", XDG_CONFIG_HOME: "config", XDG_DATA_HOME: "data", XDG_CACHE_HOME: "cache", XDG_STATE_HOME: "state", TMPDIR: "tmp", CLAUDE_CONFIG_DIR: "claude" })) {
    env[variable] = path.join(base, directory);
    mkdirSync(env[variable], { recursive: true });
  }
  mkdirSync(path.join(env.CLAUDE_CONFIG_DIR, "agents"));
  writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, "agents", "fixture-agent.md"), "---\nname: fixture-agent\ndescription: Fixture agent\n---\nFixture agent.\n");
  writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, ".claude.json"), JSON.stringify({ hasCompletedOnboarding: true, bypassPermissionsModeAccepted: true,
    customApiKeyResponses: { approved: ["fixture-unused"], rejected: [] }, projects: { [project]: { hasTrustDialogAccepted: true } } }));
  return env;
};
const settingsOf = (env) => path.join(env.CLAUDE_CONFIG_DIR, "settings.json");
const probeHandler = (id, condition) => ({ matcher: "Bash", hooks: [{ type: "command", command: `${process.execPath} ${path.join(here, "hook.mjs")} probe ${id}`, timeout: 20, ...(condition ? { if: condition } : {}) }] });
// Dashpot's own integration, beside a handler that reports every Bash call.
const integrate = (env) => {
  writeFileSync(settingsOf(env), JSON.stringify({ hooks: { PreToolUse: [probeHandler("every")] } }));
  const installed = JSON.parse(execFileSync(python, [path.join(here, "install.py"), env.CLAUDE_CONFIG_DIR, wrapper], { env, encoding: "utf8" }));
  trace("installed", installed);
};
// A headless client taking its turns as stream-json, so one session has several.
const client = (name, env, args = []) => {
  const child = spawn(path.join(bin, "claude"), ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--dangerously-skip-permissions", "--model", "fixture-model", ...args],
    { cwd: project, env, stdio: ["pipe", "pipe", "pipe"] });
  let results = 0;
  let buffer = "";
  child.stdout.on("data", (chunk) => {
    buffer += chunk;
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines) if (line.includes('"type":"result"')) results += 1;
  });
  let stderr = "";
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  children.push(child);
  return {
    turn: async (label) => {
      const before = results;
      child.stdin.write(JSON.stringify({ type: "user", message: { role: "user", content: [{ type: "text", text: `SPIKE:${label}` }] } }) + "\n");
      await waitFor(() => results > before, `${name} ${label}`);
      trace("turn", { client: name, label });
    },
    end: async () => { child.stdin.end(); await once(child, "exit"); trace("client.exit", { client: name, status: child.exitCode, stderr: stderr.slice(-500) }); },
  };
};
const children = [];
// Issue work as Dashpot publishes it, read outside every session.
const observe = (label, env) => {
  const ran = spawnSync(dashpot, ["--compact-json"], { cwd: project, env, encoding: "utf8", timeout: 60000 });
  trace("observation", { label, status: ran.status, issues: (JSON.parse(ran.stdout).agentRuns ?? []).map((run) => run.issueId).filter(Boolean) });
};

try {
  const environment = prepare("version");
  const version = execFileSync(binary, ["--version"], { env: environment, encoding: "utf8" }).trim();
  assert.equal(version, `${expectedVersion} (Claude Code)`, `unexpected Claude Code version: ${version}`);
  mkdirSync(path.join(project, ".dashpot"), { recursive: true });
  mkdirSync(path.join(project, "issues"));
  writeFileSync(path.join(project, ".dashpot", "config.json"), JSON.stringify({ projectId: "project:fixture", displayLabel: "Fixture", repositoryId: "repository:fixture", issueSource: { kind: "markdown", path: "issues" } }));
  for (const number of [1, 2, 3]) {
    const front = { id: `I_fixture_${number}`, number, reference: `issue-${number}`, state: "open", stateReason: null, labels: [], assignees: [], author: "fixture",
      relationships: { parent: null, subIssues: [], blockedBy: [], blocking: [] }, issueType: null, milestone: null, createdAt: "2026-10-01T00:00:00Z", updatedAt: "2026-10-01T00:00:00Z", closedAt: null };
    writeFileSync(path.join(project, "issues", `issue-${number}.md`), `---\n${JSON.stringify(front)}\n---\n# Fixture Issue ${number}\n\nBody.\n`);
  }
  const git = (...args) => execFileSync("git", ["-C", project, ...args], { env: environment, stdio: "pipe" });
  git("init", "--initial-branch=main");
  git("add", ".");
  git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Disposable fixture");
  const modules = ["src/dashpot/entry.py", "src/dashpot/sessions/work_refusal.py", "src/dashpot/sessions/integrate/registry.py", "src/dashpot/sessions/integrate/hooks_file.py"];
  const scripts = ["ancestry.mjs", "hook.mjs", "install.py", "run.mjs", "verify.mjs"];
  trace("environment", { version, expectedVersion, platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version, uv: execFileSync(path.join(bin, "uv"), ["--version"], { encoding: "utf8" }).trim(),
    parts, binarySHA256: sha(binary), dashpotHead: execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
    sourceSHA256: only ? undefined : Object.fromEntries([...scripts.map((file) => [file, path.join(here, file)]), ...modules.map((file) => [file, path.join(checkout, file)])].map(([name, file]) => [name, sha(file)])) });

  if (parts.includes("filters")) {
    part = "filters";
    const env = prepare(part);
    const patterns = { none: null, "dashpot work *": "Bash(dashpot work *)", "uv run dashpot work *": "Bash(uv run dashpot work *)", "* dashpot work *": "Bash(* dashpot work *)",
      "*dashpot work *": "Bash(*dashpot work *)", "*dashpot*": "Bash(*dashpot*)" };
    const ids = Object.keys(patterns);
    trace("filters", { patterns, forms: forms.map(([name, command, changes]) => ({ name, command, changes })) });
    writeFileSync(settingsOf(env), JSON.stringify({ hooks: { PreToolUse: ids.map((id, index) => probeHandler(index, patterns[id])) } }));
    const session = client("filters", env);
    await session.turn("filters-main");
    await session.end();
  }
  if (parts.includes("installed")) {
    part = "installed";
    const env = prepare(part);
    integrate(env);
    const lead = client("lead", env);
    await lead.turn("lead-start");
    observe("started", env);
    await lead.turn("lead-delegate");
    await lead.turn("lead-background");
    await waitFor(() => records.some((record) => record.kind === "model.request" && record.label === "background-child" && record.step === 2), "the background sub-agent's last request");
    observe("after the sub-agents", env);
    await lead.turn("lead-stop");
    observe("after the lead's own stop", env);
    await lead.end();
    const agent = client("agent", env, ["--agent", "fixture-agent"]);
    await agent.turn("agent-session");
    await agent.end();
    trace("removed", JSON.parse(execFileSync(python, [path.join(here, "install.py"), env.CLAUDE_CONFIG_DIR, wrapper, "--remove"], { env, encoding: "utf8" })));
  }
  for (const fails of parts.includes("failing") ? ["error", "garbage", "hang"] : []) {
    part = `failing-${fails}`;
    const env = { ...prepare(part), SPIKE_PUBLISHER_FAILS: fails };
    integrate(env);
    const lead = client("lead", env);
    await lead.turn("failing-start");
    observe("started", env);
    await lead.turn("failing-delegate");
    observe("after the sub-agent", env);
    await lead.end();
  }
  if (parts.includes("cost")) {
    part = "cost";
    const env = prepare(part);
    const input = (command, agent) => JSON.stringify({ session_id: "fixture", cwd: project, hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: { command }, ...(agent ? { agent_id: "fixture" } : {}) });
    const cases = { "bare interpreter": null, "main session": input(stop, false), "sub-agent, refused": input(stop, true), "sub-agent, another command": input("echo $(date)", true) };
    const timed = Object.fromEntries(Object.keys(cases).map((name) => [name, []]));
    for (let round = 0; round < 41; round += 1) {
      for (const [name, given] of Object.entries(cases)) {
        const began = process.hrtime.bigint();
        const ran = given === null ? spawnSync(python, ["-c", "pass"], { env }) : spawnSync(publisher, [], { env, cwd: project, input: given });
        assert.equal(ran.status, 0);
        // The first round fills the caches.
        if (round) timed[name].push(Number(process.hrtime.bigint() - began) / 1e6);
      }
    }
    for (const [name, all] of Object.entries(timed)) {
      all.sort((a, b) => a - b);
      trace("cost", { name, runs: all.length, medianMs: Math.round(all[20] * 10) / 10, p90Ms: Math.round(all[36] * 10) / 10 });
    }
  }
  part = null;
  trace("summary", { completed: true });
  console.log("All scenarios completed");
} finally {
  for (const child of children) if (child.exitCode === null && child.signalCode === null) child.kill("SIGKILL");
  for (const { server } of [sink, model]) { server.closeAllConnections(); server.close(); }
  console.log(`Metadata trace: ${tracePath}`);
}
