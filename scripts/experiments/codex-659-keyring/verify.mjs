// Independent verifier for the Codex keyring trace of Issue #659. Checks what
// each sandbox let the probe do against the claims the documents make for the
// pinned release, without importing the runner.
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
const one = (kind, label) => {
  const found = records.filter((record) => record.kind === kind && (label === undefined || record.label === label));
  assert.equal(found.length, 1, `exactly one ${kind} record ${label ?? ""}`);
  return found[0];
};
const checks = [];
const check = (claim, test) => { test(); checks.push(claim); };

// The trace names the exact sources and release that produced it.
const environment = records[0];
assert.equal(environment.kind, "environment");
assert.equal(environment.version, "codex-cli 0.180.0");
const sources = ["codex-659-keyring/probe.sh", "codex-659-keyring/run.mjs", "codex-659-keyring/secret.py", "codex-663/ancestry.mjs"].map((file) => `scripts/experiments/${file}`);
assert.deepEqual(Object.keys(environment.sourceSHA256).sort(), sources);
for (const file of sources) assert.equal(createHash("sha256").update(readFileSync(path.resolve(here, "..", "..", "..", file))).digest("hex"), environment.sourceSHA256[file], `${file} matches the hash the run recorded`);
const stopped = records.at(-1);
assert.equal(stopped.kind, "stopped");
assert.deepEqual(stopped.sourceSHA256, environment.sourceSHA256, "no source changed during the run");
assert.equal(records.filter((record) => record.kind === "run.failed").length, 0);
records.forEach((record, index) => assert.equal(record.receipt, index + 1));

const { keyringToken, plainToken, otherSecret } = environment.lengths;
const OPEN = ["no-codex", "full-access", "workspace-write-network-on"];
const CLOSED = ["workspace-write-network-off", "read-only"];
const probe = (label) => { const found = one("probe", label); assert.equal(found.exit, 0); assert.equal(found.probe.refused, false); return found; };
assert.deepEqual(records.filter((record) => record.kind === "probe").map((record) => record.label).sort(), [...OPEN, ...CLOSED].sort());

check("no synthetic value is in the trace", () => assert(!raw.includes("not-a-real-value-")));
check("the bus and the keyring were the fixture's before the first write", () => {
  const isolation = one("isolation");
  assert.deepEqual([isolation.busOwner, isolation.ownedBefore, isolation.secretsOwner, isolation.directories.length], [true, false, true, 4]);
  assert(isolation.bus.startsWith("unix:path=$ROOT/"));
  assert(records.indexOf(isolation) < records.indexOf(one("stored")));
});
check("`gh` kept one token in the keyring and the other in `hosts.yml`, mode 0600", () => {
  const stored = one("stored");
  assert.deepEqual([stored.logins, stored.tokenLengthsInHostsFile, stored.hostsMode], [[0, 0], [plainToken], "600"]);
  assert.equal(stored.otherSecret, 0);
});
check("with the network on, or with no sandbox, a command uses the login in the keyring", () => {
  for (const label of OPEN) {
    const { probe: found, requests } = probe(label);
    assert.equal(found.connect, "connected");
    assert.deepEqual(found.keyringToken, { exit: 0, length: keyringToken });
    assert.deepEqual(found.status, { exit: 0, source: "keyring" });
    assert.equal(found.apiExit, 0);
    assert(requests.some((request) => request.path === "/api/v3/user" && request.tokenLength === keyringToken));
  }
});
check("with the network off a command sees the bus's socket and is refused the connection", () => {
  for (const label of CLOSED) {
    const { probe: found, requests } = probe(label);
    assert.deepEqual([found.socketVisible, found.connect], [true, "connect EPERM"]);
    assert.deepEqual(found.keyringToken, { exit: 1, length: 0 });
    assert.deepEqual([found.status.exit, found.apiExit, requests.length], [1, 1, 0]);
  }
});
check("a secret another program keeps in the keyring is read wherever the bus can be reached, outside Codex too, and nowhere else", () => {
  for (const label of OPEN) assert.equal(probe(label).probe.otherSecretLength, otherSecret);
  for (const label of CLOSED) assert.equal(probe(label).probe.otherSecretLength, null);
});
check("where the connection is refused, `gh` says that there is no token, or that the token is invalid", () => {
  for (const label of CLOSED) {
    const { probe: found } = probe(label);
    assert.match(found.tokenSaid, /^no oauth token found for keyring\.fixture\.invalid/);
    assert.match(found.statusSaid, /The token in default is invalid/);
  }
});
check("every sandbox lets a command read the token in `hosts.yml`", () => {
  for (const label of [...OPEN, ...CLOSED]) assert.deepEqual(probe(label).probe.plainToken, { exit: 0, length: plainToken });
});
check("each sandbox was in force", () => {
  const writes = (label) => { const { probe: found } = probe(label); return [found.wroteInside, found.wroteOutside]; };
  for (const label of ["no-codex", "full-access"]) assert.deepEqual(writes(label), [true, true]);
  for (const label of ["workspace-write-network-off", "workspace-write-network-on"]) assert.deepEqual(writes(label), [true, false]);
  assert.deepEqual(writes("read-only"), [false, false]);
});
check("the run left no process", () => assert.deepEqual([stopped.killed, stopped.remaining], [0, 0]));

for (const claim of checks) console.log(`ok - ${claim}`);
