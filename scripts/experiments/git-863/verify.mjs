// Independent verifier for the trace of Issue #863: which Git commands that
// Dashpot stops can lose a gh login, and what Dashpot's reads say in a partial
// clone that may not fetch. It does not import the runner.
//
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..", "..", "..");
const [tracePath] = process.argv.slice(2).filter((argument) => argument !== "--strict");
const strict = process.argv.includes("--strict");
assert(tracePath, "Pass the trace.jsonl path");
const raw = readFileSync(tracePath, "utf8");
const records = raw.trim().split("\n").map((line) => JSON.parse(line));
const sha256 = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");
const check = (claim, test) => { test(); console.log(`ok - ${claim}`); };

const [environment] = records;
assert.equal(environment.kind, "environment");
for (const [name, digest] of Object.entries(environment.experimentSHA256)) assert.equal(sha256(path.join(here, name)), digest, `${name} matches the hash the run recorded`);
for (const [name, digest] of Object.entries(environment.sourceSHA256)) {
  let now;
  try { now = sha256(path.join(root, name)); } catch { now = "gone"; }
  if (now === digest) continue;
  assert(!strict, `${name} changed since the run`);
  console.log(`note - ${name} changed since the run`);
}

const OLD = ["2.103.0", "2.107.0"];
const NEW = "2.108.0";
const logins = records.filter((record) => record.kind === "login");
const login = (dashpot, gh, name) => {
  const found = logins.filter((record) => record.dashpot === dashpot && record.gh === gh && record.case === name);
  assert.equal(found.length, 1, `one ${dashpot} ${gh} ${name}`);
  return found[0];
};
const outcome = ({ renewals, stored }) => (renewals === 0 ? "none due" : stored === "new" ? "kept" : "lost");
const READS = ["observation-timeout", "observation-exit", "observation-ctrl-c", "preview-timeout", "preview-exit", "removal-timeout"];
const CREATES = ["create-timeout", "create-ctrl-c", "create-hook-timeout", "create-filter-timeout"];

check("the trace holds every case once, and no local path", () => {
  assert.equal(logins.length, 2 * 3 * (READS.length + CREATES.length));
  assert(!/\/(home|Users|var|tmp)\//.test(raw));
});
check("the stand-in answered a renewal after seven seconds, well past the commands' limit", () => {
  assert.equal(environment.answerAfterSeconds, 7);
  assert.equal(environment.timeoutSeconds, 2);
});
check("every stopped command had asked gh, which renewed once, and nothing was left running", () => {
  for (const record of logins) {
    assert.equal(record.processesLeft, 0);
    assert.equal(record.renewals, record.dashpot === "before" || CREATES.includes(record.case) ? 1 : 0, JSON.stringify(record));
  }
});
check("before: a Cleanup's timeout loses the login on every gh", () => {
  for (const gh of [...OLD, NEW]) for (const name of ["preview-timeout", "removal-timeout"]) assert.equal(outcome(login("before", gh, name)), "lost");
});
check("before: quitting during a Cleanup preview, and Ctrl-C, lose it before gh 2.108.0", () => {
  for (const name of ["preview-exit", "observation-ctrl-c"]) {
    for (const gh of OLD) assert.equal(outcome(login("before", gh, name)), "lost");
    assert.equal(outcome(login("before", NEW, name)), "kept");
  }
});
check("before: an observation's timeout, and the dashboard's exit during one, keep it", () => {
  for (const gh of [...OLD, NEW]) for (const name of ["observation-timeout", "observation-exit"]) assert.equal(outcome(login("before", gh, name)), "kept");
});
check("after: no observation, Cleanup preview or removal reaches the remote", () => {
  for (const gh of [...OLD, NEW]) for (const name of READS) {
    const record = login("after", gh, name);
    assert.equal(record.remoteReached, false);
    assert.equal(record.stored, "old");
    assert.match(JSON.stringify(record.answer ?? record.error), /could not fetch [0-9a-f]{40} from promisor remote/);
  }
});
check("before and after: worktree create's timeout keeps it, and Ctrl-C loses it before gh 2.108.0", () => {
  for (const dashpot of ["before", "after"]) for (const gh of [...OLD, NEW]) for (const name of CREATES) {
    assert.equal(outcome(login(dashpot, gh, name)), name === "create-ctrl-c" && gh !== NEW ? "lost" : "kept", `${dashpot} ${gh} ${name}`);
  }
});

const answers = records.filter((record) => record.kind === "answer");
const answered = (git, clone, manner) => {
  const found = answers.filter((record) => record.git === git && record.clone === clone && record.manner === manner);
  assert.equal(found.length, 1, `one ${git} ${clone} ${manner}`);
  return found[0];
};
const PATCHED = ["2.39.5", "2.45.2", "2.55.0"];
const GITS = ["2.39.3", ...PATCHED];
const PARTIAL = ["blobless", "treeless"];
const wrong = (git, clone, manner) => {
  const truth = answered(git, "full", "dashpot").answers;
  const said = answered(git, clone, manner).answers;
  assert.deepEqual(Object.keys(said), Object.keys(truth));
  return Object.keys(truth).filter((name) => said[name] !== "unknown" && JSON.stringify(said[name]) !== JSON.stringify(truth[name]));
};
check("a full clone answers everything", () => {
  assert.equal(answers.length, GITS.length * 3 * 2);
  for (const git of GITS) assert(!Object.values(answered(git, "full", "dashpot").answers).includes("unknown"));
});
check("Dashpot fetches nothing in a partial clone, and answers right or not at all, on every Git", () => {
  for (const git of GITS) for (const clone of PARTIAL) {
    const record = answered(git, clone, "dashpot");
    assert(record.missingBefore > 0);
    assert.equal(record.missingAfter, record.missingBefore);
    assert.deepEqual(wrong(git, clone, "dashpot"), []);
    for (const name of ["content of landed", "status with a staged rename", "status of a sparse checkout", "ignored in a sparse checkout"]) assert.equal(record.answers[name], "unknown", `${git} ${clone} ${name}`);
    for (const name of ["landed", "clean", "conflict", "untouched"]) assert.equal(record.answers[`commits of ${name}`], 1);
  }
});
check("GIT_NO_LAZY_FETCH does not stop Git 2.39.3 from fetching", () => {
  for (const clone of PARTIAL) { const { missingBefore, missingAfter } = answered("2.39.3", clone, "GIT_NO_LAZY_FETCH"); assert(missingAfter < missingBefore); }
});
check("under GIT_NO_LAZY_FETCH, Git 2.45.2 and 2.55.0 give a wrong status and a wrong list of ignored files", () => {
  for (const git of ["2.45.2", "2.55.0"]) for (const clone of PARTIAL) assert.deepEqual(wrong(git, clone, "GIT_NO_LAZY_FETCH"), ["status of a sparse checkout", "ignored in a sparse checkout"]);
  for (const clone of PARTIAL) assert.deepEqual(wrong("2.39.5", clone, "GIT_NO_LAZY_FETCH"), []);
});
