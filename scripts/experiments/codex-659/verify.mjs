// Independent verifier for the Codex 659 shell snapshot trace. Checks the
// recorded files, daemons and commands against the claims the harness
// reference makes for the pinned release, without importing the runner. It
// prints each measured interval.
//
//   node verify.mjs <trace.jsonl>
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const [tracePath] = process.argv.slice(2);
assert(tracePath, "Pass the trace.jsonl path");
const raw = readFileSync(tracePath, "utf8");
const records = raw.trim().split("\n").map((line) => JSON.parse(line));
const one = (kind, fields = {}) => {
  const found = records.filter((record) => record.kind === kind && Object.entries(fields).every(([key, value]) => record[key] === value));
  assert.equal(found.length, 1, `exactly one ${kind} record with ${JSON.stringify(fields)}`);
  return found[0];
};
const checks = [];
const intervals = [];
const check = (claim, test) => { test(); checks.push(claim); };
const interval = (name, ms, low, high) => {
  assert(ms >= low && ms <= high, `${name}: ${ms} ms outside [${low}, ${high}]`);
  intervals.push(`${name} ${(ms / 1000).toFixed(2)} s`);
};
const median = (values) => { const sorted = [...values].sort((a, b) => a - b); return (sorted[(sorted.length - 1) >> 1] + sorted[sorted.length >> 1]) / 2; };

// The trace names the exact sources and release that produced it.
const environment = records[0];
assert.equal(environment.kind, "environment");
assert.equal(environment.version, "codex-cli 0.180.0");
assert.match(environment.binarySHA256, /^[0-9a-f]{64}$/);
const sources = ["codex-659/run.mjs", "codex-663/ancestry.mjs", "codex-663/uds-websocket.mjs"].map((file) => `scripts/experiments/${file}`);
assert.deepEqual(Object.keys(environment.sourceSHA256).sort(), sources);
for (const file of sources) assert.equal(createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"), environment.sourceSHA256[file], `${file} matches the hash the run recorded`);
const stopped = records.at(-1);
assert.equal(stopped.kind, "stopped");
assert.deepEqual(stopped.sourceSHA256, environment.sourceSHA256, "no source changed during the run");
assert.equal(records.filter((record) => record.kind === "run.failed").length, 0);
assert.deepEqual(records.filter((record) => record.kind === "scenario.end").map((record) => record.name), environment.scenarios, "every scenario ended");
records.forEach((record, index) => assert.equal(record.receipt, index + 1));

const lengths = environment.lengths;
const INHERITED = ["GH_TOKEN", "DASHPOT_SPIKE_TOKEN", "DASHPOT_SPIKE_KEY", "DASHPOT_SPIKE_SECRET", "DASHPOT_SPIKE_PLAIN", "GH_CONFIG_DIR"];
const FILES = ["DASHPOT_SPIKE_PROFILE_TOKEN", "DASHPOT_SPIKE_RC_TOKEN"];
const EVERY = [...INHERITED, ...FILES];
const EXCLUDED = ["GH_TOKEN", "DASHPOT_SPIKE_TOKEN"];
const without = (names, dropped) => names.filter((name) => !dropped.includes(name));
const holds = (values, names, changed = {}) => assert.deepEqual(values, Object.fromEntries(names.map((name) => [name, changed[name] ?? lengths[name]])));
const start = (label) => one("thread.start", { label });
const command = (label, step = 0) => { const found = one("command", { label, step }); assert.equal(found.exitCode, 0); return found.probe; };
const onlyFile = (files) => { assert.equal(files.length, 1); assert(files[0].named, "named <thread>.<nonce>.sh"); return files[0]; };
const file = (label) => onlyFile(start(label).files);
// The first daemon started under a umask.
const daemon = (from) => records.find((record) => record.kind === "daemon.start" && record.from === from);

check("no synthetic value is in the trace", () => assert(!raw.includes("not-a-real-value-")));
check("a thread's snapshot appears before its first prompt and holds every inherited export and those of the login files", () => {
  holds(daemon("0002").environment, INHERITED);
  holds(file("default").exports, EVERY);
  interval("snapshot after thread/start", start("default").appearedMs, 0, 2000);
  assert.deepEqual(one("holding", { label: "default" }).files, ["codex-home/shell_snapshots/<default>.<nonce>.sh"]);
});
check("no snapshot and no command holds what `.bashrc` exports below its interactive guard", () => {
  assert(lengths.DASHPOT_SPIKE_GUARDED);
  assert.equal(raw.split("DASHPOT_SPIKE_GUARDED").length, 2, "only the environment record names it");
});
check("the daemon's umask sets the mode of the file, and of the directory it creates", () => {
  for (const [label, umask, mode, directory, created] of [["default", "0002", "0664", "0775", "664"], ["umask-0022", "0022", "0644", "0755", "644"], ["umask-0077", "0077", "0600", "0700", "600"]]) {
    assert.equal(daemon(umask).umask, umask);
    assert.equal(file(label).mode, mode);
    assert.equal(start(label).directoryMode, directory);
    assert.equal(command(label).umask, umask);
    assert.equal(command(label).created, created);
  }
});
check("a terminal's umask reaches the daemon it autostarts, and not one already running", () => {
  const attached = one("terminal", { label: "attached-terminal" });
  assert.deepEqual([attached.umask, attached.daemon.umask, onlyFile(attached.files).mode, attached.beforePrompt], ["0077", "0002", "0664", 1]);
  const autostarting = one("terminal", { label: "autostarting-terminal" });
  assert.deepEqual([autostarting.umask, autostarting.daemon.umask, onlyFile(autostarting.files).mode, autostarting.beforePrompt], ["0077", "0077", "0600", 1]);
  const exec = one("exec");
  assert.deepEqual([exec.umask, exec.status, onlyFile(exec.files).mode, exec.left], ["0077", 0, "0600", 0]);
});
check("Codex leaves the mode of an existing directory alone", () => {
  assert.deepEqual([start("umask-0077-directory-0775").directoryMode, file("umask-0077-directory-0775").mode], ["0775", "0600"]);
  assert.deepEqual([start("umask-0002-directory-0700").directoryMode, file("umask-0002-directory-0700").mode], ["0700", "0664"]);
  assert.equal(command("umask-0002-directory-0700").umask, "0002");
});
check("`daemon restart` takes the umask and environment of the terminal that ran it, for the threads it reloads too", () => {
  const restart = one("daemon.restart");
  const changed = { GH_TOKEN: environment.replacedGhTokenLength };
  assert(restart.replaced && restart.status === 0);
  assert.equal(restart.umask, "0022");
  holds(restart.environment, INHERITED, changed);
  assert.equal(onlyFile(restart.reloaded).mode, "0644");
  holds(restart.reloaded[0].exports, EVERY, changed);
  assert.equal(file("restart").mode, "0644");
  holds(file("restart").exports, EVERY, changed);
  holds(command("restart").vars, EVERY, changed);
});

const variant = (label) => one("variant", { label });
check("an exclusion keeps a variable out of the file and out of the commands", () => {
  holds(file("exclude").exports, without(EVERY, EXCLUDED));
  holds(command("exclude").vars, without(EVERY, EXCLUDED));
  holds(file("default-excludes").exports, ["DASHPOT_SPIKE_PLAIN", "GH_CONFIG_DIR"]);
  holds(command("default-excludes").vars, ["DASHPOT_SPIKE_PLAIN", "GH_CONFIG_DIR"]);
});
check("a `set` value reaches commands and not the file", () => {
  holds(file("set").exports, EVERY);
  holds(command("set").vars, [...EVERY, "DASHPOT_SPIKE_SET_TOKEN"]);
});
check("without the file snapshot nothing is written, and commands keep the variables", () => {
  for (const label of ["v2", "off"]) {
    assert.deepEqual([start(label).files.length, variant(label).files.length, variant(label).events], [0, 0, 0]);
    assert(variant("set").events > 0, "the watcher reports a snapshot's file");
    assert.deepEqual(variant(label).holding, variant("set").holding);
    holds(command(label).vars, EVERY);
  }
});
check("a running daemon applies an edited configuration to its next thread, and keeps a loaded thread's file", () => {
  const first = records.indexOf(one("scenario", { name: "default" }));
  const last = records.indexOf(one("scenario.end", { name: "archive" }));
  assert.equal(records.slice(first, last).filter((record) => record.kind.startsWith("daemon.")).length, 1);
  for (const label of ["exclude", "default-excludes", "set", "v2", "off"]) assert.equal(variant(label).earlierThreadFiles, 1);
});
check("the switch costs `.bashrc`'s exports where no login file reads it, and no function or alias", () => {
  const shape = (label) => { const { vars, function: hasFunction, alias, login } = command(label); return [vars, hasFunction, alias, login]; };
  for (const [label, names, defined, login] of [["linked-on", EVERY, false, false], ["linked-off", EVERY, true, true], ["linked-v2", EVERY, true, false],
    ["unlinked-on", EVERY, false, false], ["unlinked-off", without(EVERY, ["DASHPOT_SPIKE_RC_TOKEN"]), false, true], ["unlinked-v2", EVERY, true, false]]) {
    const [vars, hasFunction, alias, isLogin] = shape(label);
    holds(vars, names);
    assert.deepEqual([label, hasFunction, alias, isLogin], [label, defined, defined, login]);
  }
  assert(file("linked-on").function && file("linked-on").alias, "the file itself holds them");
});
check("a command with `login` false reads no login file, with the snapshot or without", () => {
  for (const label of ["default", "v2", "off"]) holds(command(label, 1).vars, INHERITED);
});
check("with the switch off every command runs the login files", () => {
  const cost = (label) => one("cost", { label });
  for (const speed of ["fast", "slow"]) {
    assert.deepEqual([cost(`cost-on-${speed}`).rcRunsAtStart, cost(`cost-on-${speed}`).rcRunsByCommands], [2, 0]);
    assert.deepEqual([cost(`cost-off-${speed}`).rcRunsAtStart, cost(`cost-off-${speed}`).rcRunsByCommands], [0, cost(`cost-off-${speed}`).commands]);
    assert.deepEqual([cost(`cost-v2-${speed}`).rcRunsAtStart, cost(`cost-v2-${speed}`).rcRunsByCommands], [0, 2]);
    for (const name of ["on", "off", "v2"]) intervals.push(`median command, ${name}, ${speed} .bashrc ${(median(cost(`cost-${name}-${speed}`).ms) / 1000).toFixed(2)} s`);
  }
  assert(median(cost("cost-off-fast").ms) > median(cost("cost-on-fast").ms));
  const added = median(cost("cost-off-slow").ms) - median(cost("cost-on-slow").ms);
  interval("added to a command by a 0.3 s .bashrc", added, 250, 1000);
});

check("a sandboxed command reads another thread's snapshot, with a variable its own policy excludes", () => {
  for (const label of ["reader-workspace-write", "reader-read-only"]) {
    assert.deepEqual(command(label), { readable: true, writable: false, ghTokenLength: lengths.GH_TOKEN, ownGhToken: false });
    assert.equal(command(label, 1).wroteOutside, false);
  }
  assert.equal(command("reader-workspace-write", 1).created, "664");
  assert.equal(command("reader-read-only", 1).created, "none");
});
check("a mode of 0600 does not stop a sandboxed command", () => assert.deepEqual([command("umask-0077", 1).readable, command("umask-0077", 1).ghTokenLength], [true, lengths.GH_TOKEN]));

check("the file goes with its thread", () => {
  interval("snapshot gone after the last client left", one("gone", { by: "client disconnected" }).ms, 55000, 70000);
  interval("snapshot gone after the archive", one("gone", { by: "thread archived" }).ms, 0, 2000);
  for (const [route, count] of [["stop", 6], ["SIGTERM", 1]]) {
    const ends = records.filter((record) => record.kind === "daemon.end" && record.route === route);
    assert.equal(ends.length, count, `every daemon ended by ${route}`);
    for (const end of ends) assert(end.loadedFiles > 0 && end.left === 0, `${end.label} left no file`);
  }
});
check("SIGKILL leaves the files, and only a thread that writes a snapshot sweeps them, by the rollout's age", () => {
  const left = (step) => Object.values(one("leak", { step }).left);
  const killed = one("daemon.end", { route: "SIGKILL" });
  assert.deepEqual([killed.loadedFiles, killed.left], [3, 3]);
  assert.deepEqual(one("leak", { step: "killed" }).rollouts, { "leaked-four-days": true, "leaked-two-days": true, "leaked-no-turn": false });
  const { held } = one("leak", { step: "killed" });
  assert.deepEqual(Object.keys(held), ["leaked-four-days", "leaked-two-days", "leaked-no-turn"]);
  for (const files of Object.values(held)) {
    assert.equal(onlyFile(files).mode, "0664");
    holds(files[0].exports, EVERY);
  }
  // In the order four days, two days, no turn.
  assert.deepEqual(left("killed"), [1, 1, 1]);
  assert.deepEqual(left("daemon started again"), [1, 1, 1]);
  assert.deepEqual(left("new thread, rollouts fresh"), [1, 1, 0]);
  assert.deepEqual(left("new thread, rollouts aged"), [0, 1, 0]);
  assert.deepEqual(left("leaked thread resumed"), [0, 2, 0]);
  assert.deepEqual(left("leaked thread archived"), [0, 1, 0]);
  assert.deepEqual(left("new thread, leaked thread archived"), [0, 0, 0]);
});
check("a loaded thread that has had no turn loses its file when another thread writes one", () => {
  // Three threads were loaded, by one client, and none of them had a turn.
  const from = records.indexOf(one("leak", { step: "daemon started again" }));
  const loaded = records.slice(from).filter((record) => record.kind === "thread.start");
  assert.deepEqual(loaded.map((record) => [record.label, record.files.length]), [["sweep-fresh", 1], ["sweep-aged", 1], ["sweep-archived", 1]]);
  assert.equal(records.slice(from).filter((record) => record.kind === "command").length, 0);
  assert.equal(one("daemon.end", { label: "leaked-resumed" }).loadedFiles, 1);
});
check("the run had to kill nothing, and left no process and no entry in the shared daemon directory", () => assert.deepEqual([stopped.killed.length, records.filter((record) => record.kind === "terminal.killed").length, stopped.remaining, stopped.sharedOwnBefore, stopped.sharedOwnLeft], [0, 0, 0, 0, 0]));

for (const claim of checks) console.log(`ok - ${claim}`);
for (const line of intervals) console.log(`interval - ${line}`);
