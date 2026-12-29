// Independent verifier for the Claude Code 659 credential trace. Checks the
// recorded commands, processes and files against the claims the harness
// reference makes for the pinned release, without importing the runner. It
// prints each measured interval. A Dashpot source changed since the run is a
// note, and a failure only with --strict; the experiment's own must match.
//
//   node verify.mjs <trace.jsonl[.gz]> [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";

const here = path.dirname(fileURLToPath(import.meta.url));
const strict = process.argv.includes("--strict");
const [tracePath] = process.argv.slice(2).filter((argument) => argument !== "--strict");
assert(tracePath, "Pass the trace path");
const bytes = readFileSync(tracePath);
const raw = (tracePath.endsWith(".gz") ? gunzipSync(bytes) : bytes).toString("utf8");
const records = raw.trim().split("\n").map((line) => JSON.parse(line));
const all = (kind, fields = {}) => records.filter((record) => record.kind === kind && Object.entries(fields).every(([key, value]) => record[key] === value));
const one = (kind, fields = {}) => {
  const found = all(kind, fields);
  assert.equal(found.length, 1, `exactly one ${kind} record with ${JSON.stringify(fields)}`);
  return found[0];
};
const checks = [];
const intervals = [];
const check = (claim, test) => { test(); checks.push(claim); };
const interval = (name, ms, low, high) => {
  assert(ms >= low && ms <= high, `${name}: ${ms} ms outside [${low}, ${high}]`);
  intervals.push(`${name} ${(ms / 1000).toFixed(1)} s`);
};

// The trace names the exact sources and release that produced it.
const environment = records[0];
assert.equal(environment.kind, "environment");
assert.equal(environment.version, "2.1.358 (Claude Code)");
assert.match(environment.binarySHA256, /^[0-9a-f]{64}$/);
assert.equal(environment.umask, "0002");
const sources = ["scripts/experiments/claude-162/ancestry.mjs", ...["command", "hook", "run", "values"].map((name) => `scripts/experiments/claude-659/${name}.mjs`),
  ...["harnesses", "hook_publish", "hook_records", "processes"].map((name) => `src/dashpot/sessions/${name}.py`)];
assert.deepEqual(Object.keys(environment.sourceSHA256).sort(), [...sources].sort());
const notes = [];
for (const file of sources) {
  const source = path.resolve(here, "..", "..", "..", file);
  const matches = existsSync(source) && createHash("sha256").update(readFileSync(source)).digest("hex") === environment.sourceSHA256[file];
  if (!matches && file.startsWith("src/") && !strict) notes.push(`${file} changed since this trace was recorded`);
  else assert(matches, `${file} matches the hash the run recorded`);
}
const stopped = records.at(-1);
assert.equal(stopped.kind, "stopped");
assert.deepEqual(stopped.sourceSHA256, environment.sourceSHA256, "no source changed during the run");
assert.deepEqual([all("run.failed").length, all("server.error").length], [0, 0]);
assert.deepEqual(environment.scenarios, ["clients", "moves", "background", "refresh", "retention"]);
assert.deepEqual(all("scenario.end").map((record) => record.name), environment.scenarios, "every scenario ended");
records.forEach((record, index) => assert.equal(record.receipt, index + 1));

const LAUNCH = "DASHPOT_SPIKE_LAUNCH_TOKEN";
const LOCAL = "DASHPOT_SPIKE_LOCAL_TOKEN";
const OWN = "DASHPOT_SPIKE_OWN_TOKEN";
const ENVFILE = "DASHPOT_SPIKE_ENVFILE_TOKEN";
const CWDFILE = "DASHPOT_SPIKE_CWDFILE_TOKEN";
const SETTINGS = "DASHPOT_SPIKE_SETTINGS_TOKEN";
const command = (label) => one("command", { label });
const usual = { [LAUNCH]: "launch-1", [LOCAL]: "local-main", [ENVFILE]: "envfile-startup", GH_CONFIG_DIR: "set" };
// Exactly these variables, from exactly these sources.
const holds = (label, changed = {}) => {
  const expected = Object.fromEntries(Object.entries({ ...usual, ...changed }).filter(([, source]) => source));
  assert.deepEqual(command(label).held, expected, label);
};
const login = (label) => { const { gh } = command(label); assert.equal(gh.status, 0, label); return gh.login; };
const during = (name) => records.slice(records.indexOf(one("scenario", { name })), records.indexOf(one("scenario.end", { name })));
const worker = (label) => one("worker", { label });
const disk = (label, name = "background") => {
  const found = during(name).filter((record) => record.kind === "disk" && record.label === label);
  assert.equal(found.length, 1, `exactly one disk record "${label}" in ${name}`);
  return found[0].files;
};

check("no synthetic value is in the trace, or in any request to the model", () => {
  assert(!raw.includes("not-a-real-value-"));
  assert(all("model.request").length > 50);
  for (const request of all("model.request")) assert.deepEqual(request.valuesInRequest, []);
});

check("in a linked Worktree, commands of `-p`, a terminal session and a sub-agent of each hold the launching terminal's variable, the main checkout's `settings.local.json` `env` and the `SessionStart` hook's export", () => {
  for (const label of ["print-with-child", "print-with-child-child", "terminal-with-child", "terminal-with-child-child"]) {
    assert.equal(command(label).cwd, "$ROOT/linked");
    holds(label);
  }
  assert.equal(command("print-with-child").session, command("print-with-child-child").session);
  assert.equal(command("terminal-with-child").session, command("terminal-with-child-child").session);
  holds("print-main");
});
check("a resumed `-p` session gets what the hook writes on the resume", () => {
  assert.equal(command("print-resumed").session, command("print-with-child").session);
  holds("print-resumed", { [ENVFILE]: "envfile-resume" });
});
check("no command has `CLAUDE_ENV_FILE` itself; the `SessionStart` and `CwdChanged` hooks do", () => {
  for (const record of all("command")) assert.equal(record.envFile, false, record.label);
  for (const record of all("hook")) assert.equal(record.envFile, ["SessionStart", "CwdChanged"].includes(record.event), record.event);
});
check("a linked Worktree's own `settings.local.json` applies too, and the main checkout's wins for a variable both set", () => {
  assert.equal(command("print-own-settings").cwd, "$ROOT/own");
  holds("print-own-settings", { [OWN]: "local-own" });
  holds("print-own-settings-only", { [LOCAL]: "local-own", [OWN]: "local-own" });
});
check("`--settings` gives `-p` its `env`, as JSON and as a file", () => {
  holds("print-settings-inline", { [SETTINGS]: "settings-inline" });
  holds("print-settings-file", { [SETTINGS]: "settings-file" });
});
check("`gh` uses its own stored login, the project's where `GH_CONFIG_DIR` came with the session, and `GH_TOKEN` over both", () => {
  for (const label of ["print-with-child", "print-with-child-child", "print-resumed", "terminal-with-child", "terminal-with-child-child", "spare-inline-with-child", "spare-inline-with-child-child", "direct-inline", "respawn-spare-inline", "respawn-direct-inline", "respawn-command"]) assert.equal(login(label), "gh-project-login", label);
  for (const [label, launch] of [["print-own-login", "launch-1"], ["terminal-own-login", "launch-1"], ["era-killed", "launch-4"]]) {
    holds(label, { [LAUNCH]: launch, GH_CONFIG_DIR: undefined });
    assert.equal(login(label), "gh-own-login", label);
  }
  holds("print-gh-token", { GH_TOKEN: "gh-token" });
  assert.equal(login("print-gh-token"), "gh-token");
});

check("`EnterWorktree` and `ExitWorktree` fire no `CwdChanged`, and a `cd` does", () => {
  for (const kind of ["print", "terminal", "background"]) {
    const { session } = command(`move-${kind}-managed`);
    const hooks = during("moves").filter((record) => record.kind === "hook" && record.payload.session_id === session);
    assert.deepEqual(hooks.filter((record) => record.event === "CwdChanged").map((record) => [record.payload.old_cwd, record.payload.new_cwd]),
      [["$ROOT/repository", "$ROOT/repository/nested"], ["$ROOT/repository/nested", "$ROOT/repository"]], kind);
    const tools = hooks.filter((record) => record.event === "PostToolUse" && /^(Enter|Exit)Worktree$/.test(record.payload.tool_name ?? ""));
    assert.deepEqual(tools.map((record) => [record.payload.tool_name, record.payload.cwd]), [["EnterWorktree", "$ROOT/own"], ["ExitWorktree", "$ROOT/repository"],
      ["EnterWorktree", `$ROOT/repository/.claude/worktrees/move-${kind}-managed`], ["ExitWorktree", "$ROOT/repository"]], kind);
    assert.equal(hooks.filter((record) => record.event === "SessionStart").length, 1, "the move starts no session");
  }
});
check("a session keeps its variables through a move, takes none of the entered Worktree's `settings.local.json`, and gets what a `CwdChanged` hook writes from the next command on", () => {
  for (const kind of ["print", "terminal", "background"]) {
    holds(`move-${kind}-nested`, {});
    for (const place of ["entered", "left", "managed"]) holds(`move-${kind}-${place}`, { [CWDFILE]: "envfile-cwd" });
    assert.equal(command(`move-${kind}-entered`).cwd, "$ROOT/own");
  }
});

const background = { "spare-inline-with-child": "settings-inline", "spare-inline-with-child-child": "settings-inline", "spare-file-with-child": "settings-file", "spare-file-with-child-child": "settings-file",
  "spare-plain": undefined, "direct-inline": "settings-inline", "direct-file": "settings-file" };
const respawned = { "respawn-spare-inline": "settings-inline", "respawn-spare-file": "settings-file", "respawn-direct-inline": "settings-inline", "respawn-direct-file": "settings-file", "respawn-command": "settings-inline" };
check("a `--bg` worker, its sub-agent and its respawns hold the supervisor's variable, the main checkout's `settings.local.json` `env`, the hook's export and their own `--settings`", () => {
  for (const [label, source] of Object.entries(background)) { assert.equal(command(label).cwd, "$ROOT/linked"); holds(label, { [SETTINGS]: source }); }
  for (const [label, source] of Object.entries(respawned)) holds(label, { [SETTINGS]: source, [ENVFILE]: "envfile-resume" });
});
const INLINE = "<JSON holding settings-inline>";
const FILE = "$ROOT/settings-file.json";
const settingsOf = (args) => { const at = args.indexOf("--settings"); return at < 0 ? null : args[at + 1]; };
check("a claimed spare's command line, and its PTY host's, carry no `--settings`", () => {
  for (const label of ["spare-inline-with-child", "spare-file-with-child", "spare-plain"]) {
    const { worker: spare, host } = worker(label);
    assert.deepEqual([spare.role, host.role, settingsOf(spare.args), settingsOf(host.args), spare.sources, host.sources], ["spare", "pty-host", null, null, [], []], label);
  }
  const { worker: claimed } = worker("respawn-command");
  assert.deepEqual([claimed.role, claimed.sources], ["spare", []], "`claude respawn` lands in a spare");
});
check("a dispatch with no live spare, and every replacement of a killed worker, put `--settings` on the worker's command line and its PTY host's", () => {
  assert.deepEqual(all("spares.killed").map((record) => [record.label, record.count]), [["direct-inline", 1], ["direct-file", 1]]);
  for (const [label, form, expected] of [["direct-inline", "--session-id", INLINE], ["direct-file", "--session-id", FILE], ["respawn-spare-inline", "--resume", INLINE], ["respawn-spare-file", "--resume", FILE],
    ["respawn-direct-inline", "--resume", INLINE], ["respawn-direct-file", "--resume", FILE]]) {
    const { worker: started, host } = worker(label);
    assert.equal(started.args[1], form, label);
    assert.deepEqual([host.role, settingsOf(started.args), settingsOf(host.args)], ["pty-host", expected, expected], label);
    const values = expected === INLINE ? ["settings-inline"] : [];
    assert.deepEqual([started.sources, host.sources], [values, values], label);
  }
});
const dashpot = (label) => { const { dashpot: kept } = command(label); assert(kept.length > 0, label); return kept; };
check("Dashpot's hook record, mode 0600, holds an inline value wherever the Host Process's command line does, and never one given by a file", () => {
  for (const label of ["print-settings-inline", "direct-inline", "respawn-spare-inline", "respawn-direct-inline"]) for (const kept of dashpot(label)) assert.deepEqual([kept.mode, kept.settings, kept.sources], ["0600", "inline", ["settings-inline"]], label);
  for (const label of ["print-settings-file", "direct-file", "respawn-spare-file", "respawn-direct-file"]) for (const kept of dashpot(label)) assert.deepEqual([kept.mode, kept.settings, kept.sources], ["0600", "file", []], label);
  for (const label of ["spare-inline-with-child", "spare-file-with-child", "respawn-command", "print-with-child", "print-gh-token"]) for (const kept of dashpot(label)) assert.deepEqual([kept.mode, kept.settings, kept.sources], ["0600", null, []], label);
  assert(one("disk", { label: "workers replaced" }).files.some((entry) => entry.file.includes("/.dashpot/state/sessions/")));
  assert.deepEqual(one("dashpot").records, [], "the records went when the supervisor stopped");
  assert.equal(one("dashpot.events").withValue, 0, "the Event Log holds none");
  assert(one("dashpot.events").files > 0);
});

const inherited = (source) => source.startsWith("launch-") || source === "gh-token";
check("no file held a variable a process only inherited, wherever the run looked, and a shell snapshot exports `PATH` alone", () => {
  assert.equal(all("disk").length, 13);
  for (const { label, files } of all("disk")) for (const entry of files) assert(!entry.sources.some(inherited), `${label}: ${entry.file}`);
  for (const label of ["terminal open", "end"]) {
    const { files } = one("snapshots", { label });
    assert(files.length > 0, label);
    for (const { exports } of files) assert.deepEqual(exports, ["PATH"], label);
  }
});
const roster = "$ROOT/claude-config/daemon/roster.json";
const holders = (label, name) => disk(label, name).filter((entry) => entry.file.startsWith("$ROOT/claude-config/"));
const jobFiles = (label, name) => holders(label, name).filter((entry) => /^\$ROOT\/claude-config\/jobs\/[0-9a-f]{8}\/state\.json$/.test(entry.file));
const hasRoster = (label) => holders(label).some((entry) => entry.file === roster);
check("Claude Code copies an inline `--settings` value into the job's `state.json` and `daemon/roster.json`, mode 0600, and a file's value nowhere", () => {
  for (const { label, files } of all("disk")) for (const entry of files) {
    assert.deepEqual([entry.mode, entry.sources], ["0600", ["settings-inline"]], `${label}: ${entry.file}`);
    if (entry.file === roster) assert.equal(entry.directoryMode, "0700");
    else assert.equal(entry.directoryMode, "0775");
  }
  for (const label of ["first worker running", "workers running", "workers replaced"]) assert(hasRoster(label), label);
  for (const [label, count] of [["first worker running", 1], ["workers running", 2], ["workers replaced", 2]]) assert.equal(jobFiles(label).length, count, label);
  for (const { label, files } of all("disk")) for (const entry of files) assert(entry.file === roster || entry.file.includes("/jobs/") || entry.file.includes("/.dashpot/state/sessions/"), `${label}: ${entry.file}`);
});
check("the roster has lost the value after `claude daemon stop --any`, which ends the sessions too; `state.json` keeps it until `claude rm`", () => {
  assert.equal(jobFiles("one worker stopped").length, 2);
  assert.deepEqual([hasRoster("supervisor stopped"), jobFiles("supervisor stopped").length], [false, 2]);
  assert.deepEqual(disk("jobs removed"), []);
});

const supervisor = (label) => one("supervisor", { label }).supervisor;
check("a supervisor keeps the environment of the terminal that started it, and gives a dispatch from another terminal that one", () => {
  const first = supervisor("started from terminal 1");
  assert.deepEqual(first.held, { [LAUNCH]: "launch-1", GH_CONFIG_DIR: "set" });
  assert.deepEqual([supervisor("dispatched from terminal 2").pid, supervisor("dispatched from terminal 2").held], [first.pid, first.held]);
  holds("era-later-terminal");
  assert.equal(login("era-later-terminal"), "gh-project-login", "not the second terminal's `GH_TOKEN`");
});
check("the next supervisor takes the environment of the terminal whose dispatch starts it: after a stop, a kill or its own exit", () => {
  const pids = new Set();
  for (const [label, seen, source, extra] of [["era-kept-workers", "started from terminal 3", "launch-3", { GH_TOKEN: "gh-token", GH_CONFIG_DIR: undefined }], ["era-killed", "started from terminal 4", "launch-4", { GH_CONFIG_DIR: undefined }], ["era-idle", "started from terminal 5", "launch-5", {}]]) {
    assert.equal(supervisor(seen).held[LAUNCH], source);
    holds(label, { [LAUNCH]: source, ...extra });
    pids.add(supervisor(seen).pid);
  }
  assert.equal(pids.size, 3);
  assert.equal(login("era-kept-workers"), "gh-token");
  assert.equal(supervisor("killed"), null);
});
check("a worker kept across a supervisor's stop keeps its environment, and its replacement takes the new supervisor's", () => {
  assert.deepEqual(one("survivors").alive, ["era-first", "era-later-terminal"]);
  assert.equal(command("era-survivor").session, command("era-first").session);
  holds("era-survivor");
  holds("era-survivor-replaced", { [LAUNCH]: "launch-3", [ENVFILE]: "envfile-resume", GH_TOKEN: "gh-token", GH_CONFIG_DIR: undefined });
  assert.equal(login("era-survivor-replaced"), "gh-token");
});
check("a supervisor with every session stopped leaves by itself", () => {
  const exit = one("idle.exit");
  assert(exit.gone);
  interval("idle supervisor gone after the last stop", exit.ms, 0, 30000);
});

check("Claude Code's retention sweep removes a job dated back 31 days with its transcript, keeps one dated back 29, and `claude rm` removes that one's file", () => {
  assert.deepEqual(all("aged").map((record) => [record.name, record.days, record.state]), [["kept-29-days", 29, "stopped"], ["kept-31-days", 31, "stopped"]]);
  const sweep = one("sweep");
  assert.deepEqual([sweep.earlier, sweep.ran], [true, true], "a sweep ran again once the marker of an earlier one was removed");
  interval("sweep after the terminal session opened", sweep.ms, 300000, 1200000);
  const state = (label) => one("kept", { label }).sessions;
  const there = { job: true, transcript: true };
  const gone = { job: false, transcript: false };
  assert.deepEqual(state("aged"), { "kept-29-days": there, "kept-31-days": there });
  assert.deepEqual(state("swept"), { "kept-29-days": there, "kept-31-days": gone });
  assert.deepEqual(state("removed"), { "kept-29-days": { job: false, transcript: true }, "kept-31-days": gone });
  assert.deepEqual([jobFiles("supervisor stopped", "retention").length, jobFiles("swept", "retention").length, disk("jobs removed", "retention").length], [2, 1, 0]);
});
check("the run had to kill nothing, and left no process and no entry in the shared daemon directory", () => assert.deepEqual([stopped.killed, stopped.remaining, stopped.daemonEntryLeft, environment.daemonEntryBefore], [[], 0, null, false]));

for (const claim of checks) console.log(`ok - ${claim}`);
for (const line of intervals) console.log(`interval - ${line}`);
for (const line of notes) console.log(`note - ${line}`);
