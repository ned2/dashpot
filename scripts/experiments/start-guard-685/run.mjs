// Start guard probe for Issue #685: where the shared guard of new experiment
// runners (../start-guard.mjs) lets a process start, and where it refuses. It
// runs the guard, through probe.mjs, in each of these places, once attached to
// its launcher and once by the launch AGENTS.md prescribes, `env -i … setsid -f`:
//
//   outside         below this runner, in no harness and no sandbox;
//   codex-write     under `codex sandbox`, `workspace-write`, network off;
//   codex-network   the same with network access on, as a Codex Lead has it;
//   codex-read      under `codex sandbox`, `read-only`;
//   codex-full      under `codex sandbox`, `danger-full-access`, which sets up
//                   no sandbox: a command below Codex that is not confined;
//   claude-sandbox  a Claude Code session's Bash tool, its sandbox on;
//   claude-plain    the same with the sandbox off.
//
// The Claude Code sandbox runs with `network.allowAllUnixSockets`. Without it,
// Claude Code adds a seccomp filter through `apply-seccomp`, which needs a
// nested user namespace with capabilities. The machine of the retained run
// refuses it one, so no command ran at all and that filter is not measured.
//
// `codex sandbox` starts no session and asks no model. Claude Code runs against
// a loopback Messages API fixture. Both have an isolated configuration, no
// credential, and their updaters off. The runner calls the guard itself first,
// so a finished run is also a real launch that the guard let start.
//
//   env -i PATH="$PATH" setsid -f node run.mjs <absolute codex binary> <absolute claude binary> > <log> 2>&1
//   node verify.mjs <trace.jsonl> [--strict]
//
// SPIKE_FIXTURE_PARENT names the directory the fixture is created in (default
// /var/tmp). It must be short: Claude Code puts its sandbox's sockets there.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { refuseInsideHarness } from "../start-guard.mjs";

refuseInsideHarness();

const here = path.dirname(fileURLToPath(import.meta.url));
const checkout = path.resolve(here, "..", "..", "..");
const [codexBinary, claudeBinary] = process.argv.slice(2);
for (const binary of [codexBinary, claudeBinary]) assert(binary && path.isAbsolute(binary), "Pass the absolute paths to the Codex and the Claude Code binary");
const expected = { codex: "codex-cli 0.180.0", claude: "2.1.358 (Claude Code)" };
const probe = path.join(here, "probe.mjs");
const sources = ["scripts/experiments/codex-663/ancestry.mjs", "scripts/experiments/start-guard.mjs", ...["probe.mjs", "run.mjs"].map((file) => `scripts/experiments/start-guard-685/${file}`)];

const root = mkdtempSync(path.join(process.env.SPIKE_FIXTURE_PARENT ?? "/var/tmp", "dashpot-685-"));
console.log(`Isolated fixture: ${root}`);
const tracePath = path.join(root, "trace.jsonl");
const sha = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const retained = (text) => [[root, "$ROOT"], [checkout, "$CHECKOUT"], [path.dirname(process.execPath), "$NODE"], [os.homedir(), "$HOME"]].reduce((kept, [value, name]) => kept.replaceAll(value, name), text);
let records = 0;
const trace = (kind, fields = {}) => {
  records += 1;
  appendFileSync(tracePath, retained(JSON.stringify({ kind, ...fields, receipt: records })) + "\n");
};

const bin = path.join(root, "bin");
const project = path.join(root, "project");
const searchPath = `${bin}:${path.dirname(process.execPath)}:/usr/bin:/bin`;
const environmentOf = (name, extra = {}) => {
  const env = { PATH: searchPath, TERM: "dumb", LANG: "C.UTF-8", ...extra };
  for (const [variable, directory] of Object.entries({ HOME: "home", XDG_CONFIG_HOME: "config", XDG_DATA_HOME: "data", XDG_CACHE_HOME: "cache", XDG_STATE_HOME: "state", TMPDIR: "tmp", CODEX_HOME: "codex", CLAUDE_CONFIG_DIR: "claude" })) {
    env[variable] = path.join(root, name, directory);
    mkdirSync(env[variable], { recursive: true });
  }
  return env;
};
const run = async (command, args, env) => {
  const child = spawn(command, args, { cwd: project, env, stdio: ["ignore", "pipe", "pipe"], timeout: 120000 });
  const output = { stdout: "", stderr: "" };
  for (const stream of ["stdout", "stderr"]) child[stream].on("data", (chunk) => { output[stream] += chunk; });
  const [status] = await once(child, "close");
  return { status, ...output };
};
const reportIn = (text) => { const line = text.split("\n").find((found) => found.startsWith("GUARD ")); return line ? JSON.parse(line.slice(6)) : null; };

// The same two launches everywhere. The substitution waits until the probe has
// closed its output, so a detached one is read whole, and its sandbox stays up.
const LAUNCHES = { attached: `${process.execPath} ${probe}`, detached: `env -i PATH=/usr/bin:/bin setsid -f ${process.execPath} ${probe}` };
const shell = (launch) => `out=$(${LAUNCHES[launch]} 2>&1); printf '%s\\n' "$out"`;

// The fixture model asks for both launches, one Bash call after the other.
const serve = async () => {
  const results = [];
  const server = http.createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    if (!req.url.includes("/messages") || req.url.includes("count_tokens")) { res.writeHead(404).end("{}"); return; }
    const payload = JSON.parse(raw);
    const answered = payload.messages.flatMap(({ content }) => Array.isArray(content) ? content.filter((item) => item.type === "tool_result") : []);
    const bash = payload.tools?.some((tool) => tool.name === "Bash");
    const launch = bash ? Object.keys(LAUNCHES)[answered.length] : undefined;
    if (bash) answered.forEach(({ content }, index) => { results[index] = typeof content === "string" ? content : content.map((item) => item.text ?? "").join("\n"); });
    const block = launch ? { type: "tool_use", id: `toolu_${launch}`, name: "Bash", input: {} } : { type: "text", text: "" };
    const delta = launch ? { type: "input_json_delta", partial_json: JSON.stringify({ command: shell(launch), description: "Fixture step" }) } : { type: "text_delta", text: "Fixture complete." };
    const usage = { input_tokens: 10, output_tokens: 4 };
    res.writeHead(200, { "content-type": "text/event-stream" });
    const send = (type, fields = {}) => res.write(`event: ${type}\ndata: ${JSON.stringify({ type, ...fields })}\n\n`);
    send("message_start", { message: { id: `msg_${answered.length}`, type: "message", role: "assistant", model: payload.model, content: [], stop_reason: null, stop_sequence: null, usage } });
    send("content_block_start", { index: 0, content_block: block });
    send("content_block_delta", { index: 0, delta });
    send("content_block_stop", { index: 0 });
    send("message_delta", { delta: { stop_reason: launch ? "tool_use" : "end_turn", stop_sequence: null }, usage });
    send("message_stop");
    res.end();
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return { results, url: `http://127.0.0.1:${server.address().port}`, close: () => { server.closeAllConnections(); server.close(); } };
};

mkdirSync(bin);
mkdirSync(project);
symlinkSync(codexBinary, path.join(bin, "codex"));
symlinkSync(claudeBinary, path.join(bin, "claude"));
const record = (place, launch, output, ran) => {
  const report = reportIn(output);
  trace("guard", { place, launch, report, ...(report ? {} : { output: output.slice(-500), status: ran.status, stderr: ran.stderr.slice(-500) }) });
  assert(report, `${place} ${launch}: the probe reported nothing`);
};

const codexEnv = environmentOf("codex");
writeFileSync(path.join(codexEnv.CODEX_HOME, "config.toml"), "check_for_update_on_startup = false\n\n[updater]\nautoUpdateEnabled = false\n");
const claudeEnv = (name) => environmentOf(name, { DISABLE_AUTOUPDATER: "1", DISABLE_TELEMETRY: "1", DISABLE_ERROR_REPORTING: "1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1", ANTHROPIC_API_KEY: "fixture-unused" });
const versions = { codex: (await run("codex", ["--version"], codexEnv)).stdout.trim(), claude: (await run("claude", ["--version"], claudeEnv("claude-version"))).stdout.trim() };
assert.deepEqual(versions, expected);
const git = (...args) => execFileSync("git", ["--no-optional-locks", "-C", checkout, ...args], { encoding: "utf8" }).trim();
trace("environment", { versions, platform: os.platform(), release: os.release(), arch: os.arch(), node: process.version, head: git("rev-parse", "HEAD"),
  sourcesDirty: git("status", "--porcelain", "--", ...sources) !== "", binarySHA256: { codex: sha(codexBinary), claude: sha(claudeBinary) },
  launches: LAUNCHES, sourceSHA256: Object.fromEntries(sources.map((file) => [file, sha(path.join(checkout, file))])) });

for (const launch of Object.keys(LAUNCHES)) {
  const ran = await run("sh", ["-c", shell(launch)], codexEnv);
  record("outside", launch, ran.stdout, ran);
}
const network = ["-c", "sandbox_workspace_write.network_access=true"];
for (const [place, mode, options] of [["codex-write", "workspace-write", []], ["codex-network", "workspace-write", network], ["codex-read", "read-only", []], ["codex-full", "danger-full-access", []]]) {
  for (const launch of Object.keys(LAUNCHES)) {
    const ran = await run("codex", ["sandbox", "-c", `sandbox_mode="${mode}"`, ...options, "--", "sh", "-c", shell(launch)], codexEnv);
    record(place, launch, ran.stdout, ran);
  }
}
for (const [place, sandbox] of [["claude-sandbox", { enabled: true, failIfUnavailable: true, autoAllowBashIfSandboxed: true, allowUnsandboxedCommands: false, network: { allowAllUnixSockets: true } }], ["claude-plain", { enabled: false }]]) {
  const model = await serve();
  const env = { ...claudeEnv(place), ANTHROPIC_BASE_URL: model.url };
  writeFileSync(path.join(env.CLAUDE_CONFIG_DIR, "settings.json"), JSON.stringify({ sandbox }));
  const ran = await run("claude", ["-p", "--dangerously-skip-permissions", "--model", "fixture-model", "Run the fixture."], env);
  model.close();
  Object.keys(LAUNCHES).forEach((launch, index) => record(place, launch, model.results[index] ?? "", ran));
}
trace("completed");
console.log(`Trace: ${tracePath}`);
