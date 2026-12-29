// Independent verifier for the OpenCode environment trace of Issue #659.
// Recomputes the claims the documents make for the pinned release from the
// lengths and modes the run recorded, without importing the runner.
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
const only = (found, what) => { assert.equal(found.length, 1, `exactly one ${what}`); return found[0]; };
const of = (kind) => records.filter((record) => record.kind === kind);
const command = (label) => only(of("command").filter((record) => record.label === label), `command ${label}`);
const at = (record) => records.indexOf(record);
const checks = [];
const check = (claim, test) => { test(); checks.push(claim); };

// The trace names the exact sources and release that produced it.
const environment = records[0];
assert.equal(environment.kind, "environment");
assert.equal(environment.version, "opencode v2.6.7");
const sources = ["codex-663/ancestry.mjs", "opencode-659/command.mjs", "opencode-659/plugin.js", "opencode-659/run.mjs", "session-terminal-770/panes.mjs"].map((file) => `scripts/experiments/${file}`);
assert.deepEqual(Object.keys(environment.sourceSHA256).sort(), sources);
for (const file of sources) assert.equal(createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"), environment.sourceSHA256[file], `${file} matches the hash the run recorded`);
const stopped = records.at(-1);
assert.equal(stopped.kind, "stopped");
assert.deepEqual(stopped.sourceSHA256, environment.sourceSHA256, "no source changed during the run");
assert.equal(of("run.failed").length, 0);
records.forEach((record, index) => assert.equal(record.receipt, index + 1));

const { lengths } = environment;
// The command had exactly one owner's variables, its own one included.
const has = (label, owner) => {
  const { DASHPOT_SPIKE_PLUGIN: plugin, ...rest } = command(label).vars;
  assert.equal(plugin, lengths.plugin, `${label}: the plugin's variable`);
  const length = lengths[owner];
  assert.deepEqual(rest, { GH_TOKEN: length, DASHPOT_SPIKE_TOKEN: length, DASHPOT_SPIKE_PLAIN: length, [`DASHPOT_SPIKE_ONLY_${owner.toUpperCase()}`]: length }, `${label}: ${owner}'s environment alone`);
};
const runs = of("client.run");

check("no synthetic value is in the trace", () => assert(!raw.includes("not-a-real-value-")));
check("every directory and every service was the fixture's", () => {
  const isolation = only(of("isolation"), "isolation record");
  assert.equal(isolation.service, null);
  assert(isolation.directories.length > 3 && isolation.directories.every((name) => name.startsWith("$ROOT/")));
  assert.equal(of("service.start").length, 3);
  for (const start of of("service.start")) assert.equal(start.isolated, true);
});
check("a session's commands get the environment of the client that ran it, in place of the service's", () => { has("parent-run", "run"); has("logged", "run"); });
check("a child session's commands get the service's environment, and nothing of the client's", () => {
  for (const label of ["child-first", "child-no-client", "second-first"]) has(label, "service");
  has("logged-child", "restarted");
  assert.equal(runs.length, 5);
  for (const run of runs) assert.deepEqual([run.status, run.childOfParent], [0, true]);
});
check("a session made and prompted only through the API gets the service's environment", () => has("api-only", "service"));
check("a TUI replaces what `opencode run` sent, and `opencode run` what a TUI sent", () => { has("parent-tui", "tui"); has("parent-tui-closed", "tui"); has("parent-run-again", "run"); });
check("a child keeps the service's environment while a TUI shows its parent", () => has("second-parent-shown", "service"));
check("a TUI that shows a child gives the child its own environment, whether opened on it or moved to it", () => { has("child-in-tui", "tui"); has("second-shown", "tui"); });
check("that leaves the parent's as it was", () => has("parent-child-shown", "run"));
check("a session keeps the last TUI's environment after the TUI exits", () => {
  has("child-after-tui", "tui");
  has("parent-after-tui", "tui");
  assert.deepEqual(of("tui").filter((record) => record.step === "closed").map((record) => record.shownLast), ["opencode -s <parent>", "opencode -s <parent>"], "each TUI went back to the parent as it closed");
  assert(of("tui").some((record) => record.step === "closed" && at(record) < at(command("child-after-tui")) && at(record) > at(command("child-in-tui"))));
});
check("a restarted service gives every earlier session its own environment", () => { has("child-restarted", "restarted"); has("parent-restarted", "restarted"); });
check("a client that then continues one gives it the client's again", () => has("parent-continued", "run"));
check("a global plugin's `create.before` hook reaches every command, a child's too", () => {
  for (const record of of("command")) assert.equal(record.vars.DASHPOT_SPIKE_PLUGIN, lengths.plugin, record.label);
});

const GH = (label) => { const { tokenLength, tokenExit, statusExit, apiExit } = command(label).gh; return { tokenLength, works: tokenExit === 0 && statusExit === 0 && apiExit === 0, fails: tokenExit !== 0 && statusExit !== 0 && apiExit !== 0 }; };
check("no command of the login runs had a token variable", () => {
  for (const record of of("command").filter((entry) => entry.gh)) assert.deepEqual(Object.keys(record.vars).filter((name) => !["DASHPOT_SPIKE_PLUGIN", "GH_CONFIG_DIR"].includes(name)), []);
});
check("a login at `gh`'s default place works in a session and its child", () => {
  for (const label of ["gh-default", "gh-default-child"]) assert.deepEqual(GH(label), { tokenLength: lengths.defaultLogin, works: true, fails: false });
});
check("a login in a `GH_CONFIG_DIR` only the client has works in the session and not in its child", () => {
  assert.deepEqual(GH("gh-client-only"), { tokenLength: lengths.clientLogin, works: true, fails: false });
  assert.deepEqual(GH("gh-client-only-child"), { tokenLength: 0, works: false, fails: true });
});
check("with both, the session uses the client's login and its child the default one", () => {
  assert.equal(GH("gh-both").tokenLength, lengths.clientLogin);
  assert.deepEqual(GH("gh-both-child"), { tokenLength: lengths.defaultLogin, works: true, fails: false });
});

const PRINTED = "a command printed a value";
const DELETED = "the printing session deleted";
const BEFORE = ["after the commands", "service stopped", "logging at DEBUG", "service killed", "before a command prints a value"];
check("no file held an inherited variable's value, running, stopped, killed or logging at DEBUG", () => {
  assert.deepEqual(of("disk").map((record) => record.when), [...BEFORE, PRINTED, DELETED]);
  for (const record of of("disk").filter((entry) => BEFORE.includes(entry.when))) {
    assert.deepEqual([record.found, record.passing], [[], {}], record.when);
    assert.equal(record.unreadable, 0);
    assert(record.searched > 20 && record.changes > 100);
  }
  assert(only(of("log"), "log record").debugLines > 0);
});
check("the search finds a value a command printed: its output is in the database and a `.out` file", () => {
  const { found } = only(of("disk").filter((record) => record.when === PRINTED), "search after the print");
  assert(found.every((file) => file.owners.join() === "run"));
  const output = only(found.filter((file) => file.file.endsWith(".out")), ".out file");
  assert.equal(environment.umask, "0002");
  assert.deepEqual([output.file, output.mode, output.directoryMode], ["data/opencode/shell/<project>/sh_<id>.out", "0664", "0700"]);
  const database = found.filter((file) => file !== output);
  assert(database.length && database.every((file) => /^data\/opencode\/opencode\.db(-wal)?$/.test(file.file) && file.mode === "0600"));
});
check("with that session deleted, the `.out` file and the value's bytes in the database remain, though the rows that held it are gone", () => {
  const deleted = only(of("deleted"), "deletion");
  assert(deleted.rowsBefore > 0);
  assert.deepEqual([deleted.status, deleted.rowsAfter], [404, 0]);
  const { found } = only(of("disk").filter((record) => record.when === DELETED), "search after the deletion");
  assert.deepEqual(found.map((file) => [file.file, file.mode, file.owners]), [
    ["data/opencode/opencode.db", "0600", ["run"]],
    ["data/opencode/shell/<project>/sh_<id>.out", "0664", ["run"]],
  ]);
});
check("the run left no process", () => assert.deepEqual([stopped.terminated, stopped.remaining], [[], 0]));

for (const claim of checks) console.log(`ok - ${claim}`);
