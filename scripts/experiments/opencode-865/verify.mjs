// Independent verifier for the OpenCode 865 trace. Checks what each shell had
// and what `dashpot work start` did in it, without importing the runner or
// Dashpot.
//
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const strict = process.argv.includes("--strict");
const [tracePath] = process.argv.slice(2).filter((argument) => argument !== "--strict");
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind) => records.filter((record) => record.kind === kind);
const only = (found, what) => { assert.equal(found.length, 1, `exactly one ${what}`); return found[0]; };
const checks = [];
const check = (claim, test) => { test(); checks.push(claim); };

const environment = records[0];
assert.equal(environment.kind, "environment");
assert.deepEqual([environment.version, environment.olderVersion], ["opencode v2.6.7", "opencode v2.6.6"]);
assert.equal(of("run.failed").length, 0);
records.forEach((record, index) => assert.equal(record.receipt, index + 1));
const stopped = records.at(-1);
assert.equal(stopped.kind, "stopped");
assert.deepEqual(stopped.sourceSHA256, environment.sourceSHA256, "no source changed during the run");
// A source changed since the run is reported, and fails only under --strict.
const digest = (file) => { try { return createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"); } catch { return null; } };
const drifted = Object.entries(environment.sourceSHA256).filter(([file, recorded]) => digest(file) !== recorded).map(([file]) => file);
if (drifted.length) console.log(`note - sources changed since the run: ${drifted.join(", ")}`);
assert(!(strict && drifted.length), `sources differ from the run's: ${drifted.join(", ")}`);

const phase = (label, name) => only(of("command").filter((record) => record.label === label && record.phase === name), `${name} of ${label}`);
const variables = (label) => phase(label, "start").variables;
const above = (label, name = "end") => phase(label, name).above;
const results = (label) => phase(label, "end").results;
const service = (label) => only(of("service").filter((record) => record.label === label), `service ${label}`);
const started = service("started from Codex");
const replaced = service("replaced from Codex");
const plain = service("replaced from a plain terminal");
const restarted = service("restarted from Codex after a kill");
const third = service("restarted from Codex after a second kill");
const plugin = service("started from Codex with the plugin");
const replacedPlugin = service("replaced from Codex with the plugin");

const CODEX = { CODEX_THREAD_ID: "the codex stand-in's thread", CODEX_SESSION_ID: "the codex stand-in's thread" };
const modelIn = (session) => ({ OPENCODE_SESSION_ID: session, OPENCODE: "1" });
const isDaemon = (entry) => entry.comm === "opencode-pty" && /\/opencode-pty daemon --runtime-dir /.test(entry.cmdline);
// Below the daemon of a server that runs, and below one whose server is gone.
const belowServer = (label, server, name) => { const [daemon, parent] = above(label, name); assert(isDaemon(daemon), label); assert.deepEqual([parent.pid, parent.comm], [server.pid, "opencode"], label); return daemon.pid; };
const belowOrphan = (label) => { const [daemon, parent, ...rest] = above(label); assert(isDaemon(daemon), label); assert.equal(parent.outside, true, `${label}: nothing of the fixture is above the daemon`); assert.equal(rest.length, 0); return daemon.pid; };

const LIVE = /^dashpot: the claimed Agent Session Identity does not corroborate the enclosing harness process; nothing was written$/;
const ORPHANED = /^dashpot: the claimed Agent Session Identity does not corroborate the enclosing harness, OpenCode; nothing was written$/;
const refused = (label, install, message) => { const { status, output, active } = results(label)[install]; assert.equal(status, 2, `${label} ${install}`); assert.match(output, message, `${label} ${install}`); assert.deepEqual(active, [], `${label} ${install}`); };
const startedFor = (label, install, harness, session) => { const { status, output, active } = results(label)[install]; assert.equal(status, 0, `${label} ${install}`); assert.match(output, /^started work on issue-1 /, `${label} ${install}`); assert.deepEqual(active, [{ harness, session }], `${label} ${install}`); };

const live = ["live-model", "live-api-model", "live-api-user", "live-user", "killed-model", "killed-user", "third-model"];
const held = ["model-held", "user-held"];
const inherited = ["replaced-model", "replaced-user", "replaced-api-model", "replaced-api-user", "plain-run-model"];

check("every directory and every service was the fixture's, and nothing of it was left", () => {
  const isolation = only(of("isolation"), "isolation record");
  assert.equal(isolation.service, null);
  assert(isolation.directories.length > 3 && isolation.directories.every((name) => name.startsWith("$ROOT/")));
  assert.equal(of("service").length, 7);
  for (const { executable } of of("service")) assert(executable.startsWith("$ROOT/"));
  assert.deepEqual([stopped.terminated, stopped.remaining], [[], 0]);
});
check("the stand-in for Codex, a process named codex, published a live session through Dashpot's hook", () => {
  const codex = only(of("codex"), "stand-in");
  assert.deepEqual([codex.process.comm, codex.hooks], ["codex", [0, 0]]);
});
check("`opencode run` where no service runs has a private server, gone with its daemon once the client exits", () => {
  const [daemon, server, client] = above("private-model");
  assert(isDaemon(daemon));
  assert.match(server.cmdline, /^\S+\/opencode serve --stdio /);
  assert.match(client.cmdline, /^opencode run /);
  assert.deepEqual([variables("private-model").CODEX_THREAD_ID, only(of("client.run").filter((record) => record.label === "private-model"), "run").status], [CODEX.CODEX_THREAD_ID, 0]);
  for (const install of ["before", "after"]) refused("private-model", install, LIVE);
  const left = only(of("private"), "private record");
  assert.deepEqual([left.service, left.daemons], [null, []]);
});
check("a service, and the TUI of another release that replaces it, keep the variables of the Codex shell that started them", () => {
  for (const { identityVariables } of [started, replaced, restarted, third, plugin, replacedPlugin]) assert.deepEqual(identityVariables, ["CODEX_SESSION_ID", "CODEX_THREAD_ID"]);
  assert.deepEqual(plain.identityVariables, []);
  assert.deepEqual([started, replaced, plain].map((record) => path.dirname(record.executable)), ["$ROOT/home/.opencode/bin", "$ROOT/older/bin", "$ROOT/home/.opencode/bin"]);
});
check("a model's shell and a `!` shell inherit Codex's identity, from the TUI, `opencode run` and the API alike", () => {
  for (const [label, session] of [["live-model", "main"], ["live-api-model", "api"], ["model-held", "held"], ["replaced-model", "main"], ["replaced-api-model", "api"], ["plain-run-model", "main"], ["killed-model", "main"], ["third-model", "main"]]) assert.deepEqual(variables(label), { ...modelIn(session), ...CODEX }, label);
  for (const label of ["live-user", "live-api-user", "user-held", "replaced-user", "replaced-api-user", "killed-user"]) assert.deepEqual(variables(label), CODEX, label);
});
check("below the daemon of a running server, both Dashpots refuse the claim", () => {
  for (const label of live) {
    belowServer(label, label.startsWith("killed") ? restarted : label.startsWith("third") ? third : started);
    for (const install of ["before", "after"]) refused(label, install, LIVE);
  }
});
check("the daemon outlives a server another release's TUI replaces, twice, and runs each replacement's shells", () => {
  const daemon = belowServer("live-model", started);
  for (const [record, previous] of [[replaced, started], [plain, replaced]]) {
    assert.deepEqual([record.previous, record.previousAlive], [previous.pid, false]);
    assert.deepEqual(record.daemons, [{ pid: daemon, child: "of a process outside the fixture" }]);
  }
  for (const label of [...held, ...inherited, "plain-model", "plain-user", "plain-api-model"]) assert.equal(belowOrphan(label), daemon, label);
});
check("a shell already running when its server is replaced runs on, below the orphaned daemon", () => {
  for (const label of held) { belowServer(label, started, "start"); belowOrphan(label); }
});
check("below the orphaned daemon, the earlier Dashpot starts Issue work for the Codex session", () => {
  for (const label of [...held, ...inherited]) startedFor(label, "before", "codex", "the codex stand-in's thread");
});
check("there, this Dashpot refuses and writes nothing", () => {
  for (const label of [...held, ...inherited]) refused(label, "after", ORPHANED);
});
check("the client is enough: `opencode run` from Codex's shell gives its session the identity on a server that has none", () => {
  for (const label of ["plain-model", "plain-user", "plain-api-model"]) {
    assert.deepEqual(variables(label), label === "plain-user" ? {} : modelIn(label === "plain-model" ? "main" : "api"));
    for (const install of ["before", "after"]) refused(label, install, /^dashpot: no supported agent session encloses this command/);
  }
  assert(phase("plain-run-model", "end").receipt > plain.receipt && phase("plain-run-model", "end").receipt < restarted.receipt);
});
check("an OpenCode terminal runs directly below the replacement server, and is refused by both", () => {
  assert.deepEqual(variables("replaced-terminal"), CODEX);
  assert.deepEqual([above("replaced-terminal")[0].pid, above("replaced-terminal")[0].comm], [replaced.pid, "opencode"]);
  for (const install of ["before", "after"]) refused("replaced-terminal", install, LIVE);
});
check("a SIGKILL of the server ends the daemon it started, with the command running there, and one it had taken over", () => {
  const [adopting, owning] = of("killed");
  assert.equal(of("killed").length, 2);
  assert.deepEqual([adopting.pid, owning.pid], [plain.pid, restarted.pid]);
  assert.equal(belowOrphan("plain-run-model"), plain.daemons[0].pid);
  const running = only(of("command.running"), "running command");
  assert.deepEqual([running.label, running.alive, running.daemons], ["cut-held", true, [{ pid: belowServer("cut-held", restarted, "start"), child: "of the running server" }]]);
  assert.deepEqual([adopting.daemons, owning.daemons, owning.commandAlive], [[], [], false]);
  assert.equal(of("command").filter((record) => record.label === "cut-held" && record.phase === "end").length, 0);
  assert.deepEqual([restarted.daemons, third.daemons], [[], []]);
});
check("`opencode service stop` ends both kinds of daemon too", () => {
  belowServer("third-model", third);
  belowOrphan("plugin-model");
  assert.deepEqual(of("service.stop").map(({ label, daemons }) => [label, daemons]), [["before the plugin", []], ["last", []]]);
});
check("with Dashpot's plugin, OpenCode's own claim starts its session's work, below an orphaned daemon too", () => {
  belowServer("plugin-live-model", plugin);
  assert.equal(belowOrphan("plugin-model"), replacedPlugin.daemons[0].pid);
  for (const label of ["plugin-live-model", "plugin-model"]) {
    const { OPENCODE_SESSION_ID: session, DASHPOT_OPENCODE_PID: pid, CODEX_THREAD_ID: thread } = variables(label);
    assert.deepEqual([session, pid, thread], ["main", "the running server", "blank"]);
    for (const install of ["before", "after"]) startedFor(label, install, "opencode", "main");
  }
});
check("with it, CODEX_THREAD_ID is blank and CODEX_SESSION_ID is not, in both kinds of shell", () => {
  for (const label of ["plugin-live-model", "plugin-model", "plugin-user"]) assert.deepEqual([variables(label).CODEX_THREAD_ID, variables(label).CODEX_SESSION_ID], ["blank", CODEX.CODEX_SESSION_ID], label);
});
check("with it, a `!` shell there has no claim, and is told that it is the user's", () => {
  belowOrphan("plugin-user");
  assert.deepEqual([variables("plugin-user").CODEX_THREAD_ID, variables("plugin-user").OPENCODE_SESSION_ID], ["blank", undefined]);
  for (const install of ["before", "after"]) refused("plugin-user", install, /this command runs in a shell the user started in OpenCode/);
});

for (const claim of checks) console.log(`ok - ${claim}`);
