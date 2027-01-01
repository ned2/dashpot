// Independent verifier for the start guard trace of Issue #685. Checks what
// the guard answered in each place against the facts the probe read there,
// without importing the guard, the probe or the runner.
//
//   node verify.mjs <trace.jsonl> [--strict]
//
// A source changed since the run is reported as a note. `--strict` fails on it.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const checkout = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const [tracePath, option] = process.argv.slice(2);
assert(tracePath, "Pass the trace.jsonl path");
const strict = option === "--strict";
assert(strict || option === undefined, `unknown option ${option}`);
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const check = (claim, test) => {
  try { test(); } catch (error) { throw new Error(`[${claim}] ${error.message}`); }
  console.log(`ok - ${claim}`);
};
const reportOf = (place, launch) => {
  const found = records.filter((record) => record.kind === "guard" && record.place === place && record.launch === launch);
  assert.equal(found.length, 1, `exactly one record for ${place} ${launch}`);
  return found[0].report;
};
// What the message lists after the launch it advises.
const signals = (report) => report.refusal === null ? [] : report.refusal.slice(report.refusal.indexOf("<runner>`: ") + 11).split("; ");
const harnesses = (report) => report.above.filter((comm) => /^(claude|codex|opencode)/.test(comm));

const CODEX_SANDBOXES = ["codex-write", "codex-network", "codex-read"];
const PLACES = ["outside", ...CODEX_SANDBOXES, "codex-full", "claude-sandbox", "claude-plain"];

check("the run is whole and names its releases and sources", () => {
  const [environment, ...rest] = records;
  assert.deepEqual(environment.versions, { codex: "codex-cli 0.180.0", claude: "2.1.358 (Claude Code)" });
  assert.equal(environment.sourcesDirty, false, "the sources were committed when the run began");
  assert.deepEqual(Object.keys(environment.sourceSHA256).sort(), ["codex-663/ancestry.mjs", "start-guard-685/probe.mjs", "start-guard-685/run.mjs", "start-guard.mjs"].map((file) => `scripts/experiments/${file}`));
  records.forEach((record, index) => assert.equal(record.receipt, index + 1));
  assert.deepEqual(rest.map((record) => record.kind), [...PLACES.flatMap(() => ["guard", "guard"]), "completed"]);
  assert.match(environment.launches.detached, /^env -i PATH=\S+ setsid -f /);
});
check("outside every harness and sandbox the guard lets both launches start", () => {
  for (const launch of ["attached", "detached"]) {
    const report = reportOf("outside", launch);
    assert.deepEqual([report.refusal, report.noNewPrivs, report.seccomp, harnesses(report)], [null, "0", "0", []]);
  }
});
check("under `codex sandbox` the kernel's signals refuse every launch, with network access on or off", () => {
  for (const place of CODEX_SANDBOXES) {
    for (const launch of ["attached", "detached"]) {
      const report = reportOf(place, launch);
      assert.deepEqual([report.noNewPrivs, report.seccomp], ["1", "2"]);
      assert.deepEqual(signals(report).slice(0, 2), ["NoNewPrivs is 1", "Seccomp is 2"], `${place} ${launch}`);
    }
  }
});
check("there the ancestry check alone sees no harness, though Codex is pid 1", () => {
  for (const place of CODEX_SANDBOXES) {
    for (const launch of ["attached", "detached"]) {
      const report = reportOf(place, launch);
      assert.deepEqual([harnesses(report), report.pid1], [[], "codex"]);
    }
  }
});
check("`codex sandbox` sets its variable only with network access off, and `env -i` strips it", () => {
  const variable = "CODEX_SANDBOX_NETWORK_DISABLED";
  for (const place of CODEX_SANDBOXES) {
    const expected = place === "codex-network" ? [] : [variable];
    assert.deepEqual(reportOf(place, "attached").codexVariables.filter((name) => name !== "CODEX_HOME"), expected);
    assert.deepEqual(signals(reportOf(place, "attached")).slice(2), expected.map((name) => `${name} is set`));
    assert.deepEqual([reportOf(place, "detached").codexVariables, signals(reportOf(place, "detached")).slice(2)], [[], []]);
  }
});
check("below an unsandboxed harness the ancestry check refuses an attached launch, and a detached one starts", () => {
  for (const [place, harness] of [["codex-full", "codex"], ["claude-plain", "claude"]]) {
    const attached = reportOf(place, "attached");
    assert.deepEqual([attached.noNewPrivs, attached.seccomp, harnesses(attached)], ["0", "0", [harness]]);
    assert.equal(signals(attached).length, 1);
    assert.match(signals(attached)[0], new RegExp(`^pid \\d+ above it is ${harness}$`));
    const detached = reportOf(place, "detached");
    assert.deepEqual([detached.refusal, detached.noNewPrivs, detached.seccomp, harnesses(detached)], [null, "0", "0", []]);
  }
});
check("a sandboxed Claude Code shell is refused for NoNewPrivs alone", () => {
  for (const launch of ["attached", "detached"]) {
    const report = reportOf("claude-sandbox", launch);
    assert.deepEqual([report.noNewPrivs, report.seccomp, harnesses(report)], ["1", "0", []]);
    assert.deepEqual(signals(report), ["NoNewPrivs is 1"]);
  }
});
const changed = Object.entries(records[0].sourceSHA256).filter(([file, recorded]) => createHash("sha256").update(readFileSync(path.join(checkout, file))).digest("hex") !== recorded).map(([file]) => file);
if (strict) assert.deepEqual(changed, [], "sources changed since this trace was recorded");
for (const file of changed) console.log(`note - ${file} changed since this trace was recorded`);
console.log("verified");
