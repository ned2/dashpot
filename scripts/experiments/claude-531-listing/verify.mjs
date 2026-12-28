// Independent verifier for the Issue #531 listing trace: what running
// `claude agents --json` changed in each configuration, and what it cost.
// It reads the trace without importing the runner. It was written after the
// run it checks, so the trace holds no hash of it. That run is the one that
// decided the question: it is kept as it was, and is not repeated.
//
//   node verify.mjs <trace.jsonl>
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const checkout = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const [tracePath] = process.argv.slice(2).filter((argument) => !argument.startsWith("--"));
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind, predicate = () => true) => records.filter((record) => record.kind === kind && predicate(record));
const one = (kind, predicate = () => true) => {
  const found = of(kind, predicate);
  assert.equal(found.length, 1, `exactly one ${kind} record, not ${found.length}`);
  return found[0];
};
const checks = [];
const check = (claim, test) => { try { test(); } catch (error) { error.message = `${claim}: ${error.message}`; throw error; } checks.push(claim); };

const environment = records[0];
assert.equal(environment.kind, "environment");
const changed = Object.entries(environment.sourceSHA256)
  .filter(([file, digest]) => !existsSync(path.join(checkout, file)) || createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex") !== digest)
  .map(([file]) => file);
assert.deepEqual(changed, [], "the runner and its helpers are the ones the run recorded");

const effects = (label, form, traced) => of("effects", (record) => record.label === label && record.form === form && record.traced === traced);
const guarded = (label) => { const [found, ...rest] = effects(label, "guarded", true); assert.equal(rest.length, 0); return found; };
const LOCK = (directory) => `mkdir $ROOT/${directory}/.oauth_refresh.lock`;
const ENSURED = (directory) => `mkdir $ROOT/${directory} EEXIST`;
const unchanged = (record) => { assert.deepEqual(record.wrote ?? {}, {}); assert.deepEqual(record.files, []); };
const EXPIRING = ["login-expired", "login-near-expiry"];

check("The run finished on Claude Code 2.1.358 with the updater off, and left no process running", () => {
  assert.equal(environment.version, "2.1.358 (Claude Code)");
  assert.deepEqual(environment.forms, { plain: ["DISABLE_AUTOUPDATER"], guarded: ["DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] });
  assert.deepEqual(of("part").map((record) => record.part), ["configurations", "cost"]);
  assert.deepEqual([...of("part.failed"), ...of("server.error")], []);
  one("complete");
  assert.equal(one("cleanup.remaining").count, 0);
});

check("The guarded command took the login refresh lock in 1 of 50 runs, with an expired login in a configuration that names a key helper, a status line command, hooks and an MCP server", () => {
  const record = guarded("helpers");
  assert.equal(record.runs, 50);
  assert.equal(record.wrote[LOCK("config-helpers")], 1);
  assert.equal(record.wrote["rmdir $ROOT/config-helpers/.oauth_refresh.lock"], 1);
});

check("In 100 guarded runs each with an expired login and with one near its expiry, and nothing of that kind, none took the lock or wrote anything, and 100 untraced runs with each changed no file", () => {
  for (const label of EXPIRING) {
    assert.equal(guarded(label).runs, 100);
    unchanged(guarded(label));
    const [untraced] = effects(label, "guarded", false);
    assert.deepEqual([untraced.runs, untraced.files], [100, []]);
  }
});

check("Signed out or with a valid login, where `.claude.json` existed, no traced run of either form took the lock or wrote anything, and no untraced one changed a file", () => {
  for (const label of ["signed-out", "login-valid"]) {
    assert.equal(guarded(label).runs, 100);
    for (const record of of("effects", (entry) => entry.label === label)) unchanged(record);
  }
});

check("With an expired login or one near its expiry, guarded runs tried to create the configuration directory, as every plain run did; signed out or with a valid login, where `.claude.json` existed, no traced run did, but one run in each set that began without that file did", () => {
  assert.equal(guarded("login-expired").refused[ENSURED("config-login-expired")], 100);
  assert.equal(guarded("login-near-expiry").refused[ENSURED("config-login-near-expiry")], 99);
  assert.equal(guarded("helpers").refused[ENSURED("config-helpers")], 49);
  for (const label of EXPIRING) for (const record of effects(label, "plain", true)) assert.equal(record.refused[ENSURED(`config-${label}`)], record.runs);
  for (const label of ["signed-out", "login-valid"]) for (const form of ["plain", "guarded"]) for (const record of effects(label, form, true)) assert.equal(record.refused[ENSURED(`config-${label}`)], undefined);
  assert.equal(guarded("unused-configuration").refused[ENSURED("config-unused")], 1);
  assert.equal(guarded("default-configuration-named").refused[ENSURED("home-default/.claude")], 1);
});

check("The plain command took the lock in 17 and 16 of 20 runs with an expired login, and in 9 and 16 of 20 with one near its expiry, left the lock's owner file behind, and in 8, 8, 5 and 11 of those runs took a second lock beside the configuration directory, which no guarded run did", () => {
  assert.deepEqual(EXPIRING.map((label) => effects(label, "plain", true).map((record) => record.wrote[LOCK(`config-${label}`)])), [[17, 16], [9, 16]]);
  assert.deepEqual(EXPIRING.map((label) => effects(label, "plain", true).map((record) => record.wrote[`mkdir $ROOT/config-${label}.lock`])), [[8, 8], [5, 11]]);
  for (const label of [...EXPIRING, "helpers"]) assert.equal(guarded(label).wrote[`mkdir $ROOT/config-${label}.lock`], undefined);
  for (const label of EXPIRING) for (const record of [...effects(label, "plain", true), ...effects(label, "plain", false)]) {
    assert.equal(record.runs, 20);
    assert.deepEqual(record.files, [`added $ROOT/config-${label}/.oauth_refresh.lock.owner`]);
  }
});

check("No run of either form sent a refresh request or changed a login file", () => {
  for (const record of of("effects")) {
    assert(Object.keys(record.requests).every((request) => request === "HEAD api.anthropic.com/api/hello"), record.label);
    assert(record.files.every((file) => !file.includes(".credentials.json")), record.label);
  }
  assert(of("login").every((record) => record.renewed !== true));
});

check("The only name looked up was api.anthropic.com: by every traced plain run, and by untraced guarded runs with a valid login, which opened 2 connections in 100 runs", () => {
  for (const record of of("effects")) assert(Object.keys(record.lookups).every((name) => name === "api.anthropic.com"), record.label);
  for (const record of of("effects", (entry) => entry.form === "plain")) assert(record.lookups["api.anthropic.com"] > 0 && (!record.traced || record.connected["127.0.0.53:53"] === record.runs), record.label);
  const [valid] = effects("login-valid", "guarded", false);
  assert.deepEqual([valid.runs, valid.lookups["api.anthropic.com"], valid.connections], [100, 196, 2]);
  const others = of("effects", (entry) => entry.form === "guarded" && entry !== valid);
  assert(others.every((entry) => entry.connections === 0 && Object.keys(entry.lookups).length === 0));
});

check("The guarded command created `.claude.json` and a backup where there was none, also when CLAUDE_CONFIG_DIR named the default directory, whose own `.claude.json` lies beside it", () => {
  for (const [label, directory] of [["unused-configuration", "config-unused"], ["default-configuration-named", "home-default/.claude"]]) {
    assert(guarded(label).files.includes(`added $ROOT/${directory}/.claude.json`), label);
    assert(guarded(label).files.some((file) => file.startsWith(`added $ROOT/${directory}/backups/.claude.json.backup.`)), label);
  }
});

check("The guarded command, traced, wrote nothing when signed out, with a valid login, in the default directory left unnamed, or in a configuration made by 2.1.353", () => {
  assert.equal(environment.olderVersion, "2.1.353");
  for (const label of ["signed-out", "login-valid", "default-configuration", "older-release-configuration"]) unchanged(guarded(label));
});

check("No traced run started a program, and no run at all published a hook, started a supervisor or left a process", () => {
  for (const record of of("effects")) {
    assert.deepEqual(record.started ?? {}, {}, record.label);
    assert.deepEqual(record.hooks, []);
    assert.deepEqual([record.processes, record.supervisors], [[0, 0], [0, 0]]);
  }
  assert.equal(one("helpers").ran, false);
});

check("With no session running every run exited 0 and listed none, whatever the login", () => {
  for (const record of of("effects")) assert.deepEqual(record.answers, { [JSON.stringify({ exit: 0, listed: [] })]: record.runs }, record.label);
});

check("Guarded runs cut short with an expired login, 89 by SIGKILL and 67 by SIGTERM, left no file and no process", () => {
  assert.deepEqual(of("killed").map((record) => [record.signal, record.cut, record.files, record.processes]), [["SIGKILL", 89, [], 0], ["SIGTERM", 67, [], 0]]);
});

check("With no session, the guarded command took a median of 62 ms of wall time, 64 ms of CPU time and 100 MB warm, and 193 ms cold", () => {
  const median = (evict, field) => {
    const values = one("cost", (record) => record.form === "guarded" && record.evict === evict).samples.map((sample) => sample[field]).sort((left, right) => left - right);
    return (values[(values.length - 1) >> 1] + values[values.length >> 1]) / 2;
  };
  assert.deepEqual([median(false, "wallMs"), median(false, "cpuMs"), median(false, "peakKB") / 1000, median(true, "wallMs")].map(Math.round), [62, 64, 100, 193]);
});

for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`Verified ${checks.length} claims against ${records.length} records.`);
