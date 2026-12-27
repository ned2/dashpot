// Independent verifier for the Codex 717 same-Worktree resume trace. Checks
// the recorded hooks, daemon notifications, Dashpot views, Event Logs and
// `work show` answers against the claims the harness reference makes for the
// pinned release, for Dashpot at the base commit and at the fix, without
// importing the runner or Dashpot. It prints each measured interval.
//
//   node verify.mjs <trace.jsonl> [--strict]
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const strict = process.argv.includes("--strict");
const [tracePath] = process.argv.slice(2).filter((argument) => argument !== "--strict");
assert(tracePath, "Pass the trace.jsonl path");
const records = readFileSync(tracePath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
const of = (kind) => records.filter((record) => record.kind === kind);
const one = (kind, predicate = () => true) => {
  const found = of(kind).filter(predicate);
  assert.equal(found.length, 1, `exactly one ${kind} record`);
  return found[0];
};
const ISSUE_A = "$ROOT/repository.worktrees/issue-a";
const ISSUE_B = "$ROOT/repository.worktrees/issue-b";
const WINDOW = 10000;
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
assert.equal(environment.version, "codex-cli 0.180.0");
assert.match(environment.binaryTarget, /\/0\.180\.0-x86_64-unknown-linux-musl\/bin\/codex$/);
assert.match(environment.binarySHA256, /^[0-9a-f]{64}$/);
const scripts = ["codex-717/run.mjs", ...["hook.mjs", "command.mjs", "ancestry.mjs", "uds-websocket.mjs"].map((file) => `codex-663/${file}`)];
const modules = ["hook.py", ...["hook_publish.py", "hook_records.py", "hook_scan.py", "deferred_end.py", "session_exits.py", "work.py", "work_store.py",
  "work_reconciliation.py", "liveness.py", "processes.py", "harnesses.py", "ended_run_notices.py"].map((file) => `sessions/${file}`)].map((file) => `src/dashpot/${file}`);
assert.deepEqual(Object.keys(environment.sourceSHA256).sort(), [...scripts, ...modules].sort());
assert.deepEqual(one("sources.after").sourceSHA256, environment.sourceSHA256, "no source changed during the run");
const digestOf = (file) => existsSync(file) ? createHash("sha256").update(readFileSync(file)).digest("hex") : null;
// The experiment's scripts change only with a new trace, so they must match.
for (const file of scripts) assert.equal(digestOf(path.resolve(here, "..", file)), environment.sourceSHA256[file], `${file} matches the hash the run recorded`);
// Dashpot's modules keep changing after the trace is retained; a difference
// is reported, and fails only under --strict.
const checkout = path.resolve(here, "..", "..", "..");
const drifted = modules.filter((file) => digestOf(path.join(checkout, file)) !== environment.sourceSHA256[file]);
assert(!(strict && drifted.length), `Dashpot modules differ from the run's: ${drifted.join(", ")}`);
// The base install ran the base commit's settler, not the fixed one.
assert.equal(environment.base.revision, "6c1d3c108385c62bac75fe0f4c02a56d2ff61d87");
assert.deepEqual(Object.keys(environment.base.sourceSHA256).sort(), modules.filter((file) => !file.endsWith("ended_run_notices.py")).sort());
assert.notEqual(environment.base.sourceSHA256["src/dashpot/sessions/deferred_end.py"], environment.sourceSHA256["src/dashpot/sessions/deferred_end.py"]);

const names = ["retry-base", "retry-head", "client-base", "client-head", "daemon-base", "daemon-head", "elsewhere-head", "late-head", "park-head", "idle-head", "quit-head",
  "attach-base", "attach-head", "outlive-head", "stop-head"];
assert.deepEqual(of("scenario").map((record) => record.name), ["hook-trust", "daemon-start", ...names]);
const outcome = (name) => one("outcome", (record) => record.scenario === name);
const issueOf = (name) => `I_fixture_${outcome(name).issue}`;
const view = (name, label) => {
  const found = one("dashpot.view", (record) => record.scenario === name && record.label === label);
  assert.equal(found.status, 0);
  assert.equal(found.install, name.endsWith("-base") ? "base" : "head");
  return found.agentRuns;
};
const daemons = of("daemon.ready").map((record) => record.pid);
const hooksOf = (name, event) => outcome(name).hooks.filter((hook) => hook.event === event);
// A session's first incarnation is the daemon's; the hooks after its first
// SessionEnd are the resumed one's.
const firstEnd = (name) => hooksOf(name, "SessionEnd")[0];
const resumedStart = (name) => {
  const [first, second, ...more] = hooksOf(name, "SessionStart");
  assert.equal(first.source, "startup");
  assert.equal(second.source, "resume");
  // `quit-head` resumes once more after its client has gone.
  assert.equal(more.length, name === "quit-head" ? 1 : 0);
  return second;
};
// Work Store changes the SessionEnd hooks and settlers reported, in order.
const changes = (name) => one("dashpot.events", (record) => record.scenario === name).events
  .filter((event) => event["event.name"] === "hook.outcome" && event["dashpot.process.kind"] === "hook:codex:SessionEnd")
  .map((event) => { assert.equal(event["dashpot.outcome.result"], "succeeded"); return event["dashpot.work_store.change"]; });
const shown = (name, step) => {
  const probe = outcome(name).probes[step];
  assert.deepEqual(probe.args, ["work", "show"]);
  assert.equal(probe.status, 0);
  const line = probe.stdout.split("\n")[0];
  const match = line.match(/^codex pid (\d+): \S+ \((\S+)\) since (\S+)$/);
  if (!match) { assert.match(line, /^no active Issue work at this worktree/); return null; }
  return { host: Number(match[1]), issue: match[2], startedAt: match[3] };
};
const bound = (name) => {
  const runs = view(name, "bound").filter((run) => run.issueId === issueOf(name));
  assert.equal(runs.length, 1);
  return runs[0];
};
const kept = (name, label, host, orphaned = false) => {
  const before = bound(name);
  const runs = view(name, label);
  const [run, ...more] = runs.filter((found) => found.issueId);
  assert(run, `${name} ${label}: a run is listed`);
  assert.equal(more.length, 0);
  assert.deepEqual([run.id, run.issueId, run.startedAt, run.workingDirectory, run.orphaned], [before.id, before.issueId, before.startedAt, ISSUE_A, orphaned]);
  assert.equal(run.processOrSession, `codex pid ${host}`);
  return runs;
};
// The resumed session is listed, live, with no Issue.
const unbound = (name, label, worktree = ISSUE_A) => {
  const [run, ...more] = view(name, label);
  assert(run, `${name} ${label}: the session is listed`);
  assert.equal(more.length, 0);
  assert.equal(run.id, `codex-session:${outcome(name).session}`);
  assert.equal(run.issueId, null);
  assert.equal(run.workingDirectory, worktree);
};
const gone = (name, label) => assert.deepEqual(view(name, label), [], `${name} ${label}: nothing is listed`);

check("Every scenario finished, every wait was met, every hook reached Dashpot's real publisher and exited 0, and no fixture process or shared daemon entry was left", () => {
  assert(of("scenario.end").every((record) => record.ok));
  assert.equal(of("scenario.end").length, names.length + 1);
  assert(of("wait").every((record) => record.met), "every wait met");
  assert(of("hook").length > 0);
  for (const record of of("hook")) assert.equal(record.publisher.status, 0, `${record.event} publisher status`);
  assert.equal(of("runner.error").length, 0);
  assert.deepEqual(one("cleanup.left").processes, []);
  assert.deepEqual(one("cleanup.remaining").pids, []);
  const shared = one("shared-daemon-dir");
  assert.deepEqual([shared.ownBound, shared.ownBefore, shared.ownLeft], [true, 0, 0]);
});

check("Every session began on the managed daemon in Issue Worktree A and bound its own Issue there", () => {
  for (const name of names) {
    const [start] = hooksOf(name, "SessionStart");
    assert(start.host.daemon && daemons.includes(start.host.pid));
    assert.equal(start.cwd, ISSUE_A);
    assert.equal(outcome(name).probes.first.status, 0);
    assert.equal(bound(name).processOrSession, `codex pid ${start.host.pid}`);
  }
});

const unloaded = names.filter((name) => !name.startsWith("attach-"));
check("The daemon unloaded each thread about 60 s after its last terminal exited, publishing SessionEnd with reason `other`, whose end Dashpot deferred", () => {
  const waits = unloaded.map((name) => {
    const end = firstEnd(name);
    assert.equal(end.reason, "other");
    assert.equal(end.host.pid, hooksOf(name, "SessionStart")[0].host.pid);
    assert.equal(changes(name)[0], "deferred");
    return end.at - outcome(name).exitedAt;
  });
  interval("shortest exit to SessionEnd", Math.min(...waits), 50000, 75000);
  interval("longest exit to SessionEnd", Math.max(...waits), 50000, 75000);
});

const inClient = ["retry-base", "retry-head", "client-base", "client-head", "late-head", "idle-head", "quit-head", "outlive-head"];
const onDaemon = ["daemon-base", "daemon-head", "elsewhere-head", "park-head", "attach-base", "attach-head", "stop-head"];
check("A resume with launch options ran in its own client, a Host Process other than the daemon; a resume with none was hosted by the daemon", () => {
  for (const name of [...inClient, ...onDaemon]) {
    const resume = one("terminal.start", (record) => record.name === `${name}-t2`);
    const before = firstEnd(name).host.pid;
    const start = resumedStart(name);
    assert.equal(start.host.comm, "codex");
    const options = resume.args.slice(4).some((argument) => argument === "--sandbox");
    assert.equal(options, inClient.includes(name));
    if (options) { assert.notEqual(start.host.pid, before, name); assert.equal(start.host.daemon, false); } else assert.equal(start.host.pid, before, name);
  }
});

const inWindow = ["retry-base", "retry-head", "client-base", "client-head", "daemon-base", "daemon-head", "elsewhere-head", "quit-head", "attach-base", "attach-head", "outlive-head", "stop-head"];
check("These resumed sessions published SessionStart inside the settler's 10 s window", () => {
  for (const name of inWindow) interval(`${name} SessionEnd to SessionStart`, resumedStart(name).at - firstEnd(name).at, 0, WINDOW - 500);
});

check("A resume retried with `r` was refused while the daemon held the thread, then resumed without sending its prompt, and SessionStart came once the prompt was typed", () => {
  for (const name of ["retry-base", "retry-head"]) {
    const resume = one("resume.started", (record) => record.name === `${name}-t2`);
    assert(resume.conflicts > 0 && resume.presses.length > 0 && resume.typed && resume.met);
    const typed = one("terminal.type", (record) => record.name === `${name}-t2` && record.text === `SPIKE:${name}-resume`).receiptTime;
    assert(resume.firstConflictAt < firstEnd(name).at && firstEnd(name).at < typed && typed < resume.firstRequestAt);
    interval(`${name} prompt to SessionStart`, resumedStart(name).at - typed, 0, 10000);
  }
});

check("At the base commit the run was lost each way: the resumed turn's `work show` still named the Issue, the settler then ended the run, and the live session was left unbound", () => {
  for (const name of ["retry-base", "client-base", "daemon-base", "attach-base"]) {
    const early = shown(name, "resume");
    assert.deepEqual([early.issue, early.host], [issueOf(name), firstEnd(name).host.pid]);
    assert.equal(changes(name)[1], "ended");
    unbound(name, "settled");
    assert.equal(shown(name, "again"), null);
    gone(name, "ended");
  }
});

check("With the fix, a session resumed in its own client keeps its run, handed to that client with the same identity, startedAt and Issue, and the client's own exit ends it", () => {
  for (const name of ["retry-head", "client-head"]) {
    const client = resumedStart(name).host.pid;
    assert.equal(kept(name, "settled", client).length, 1);
    const later = shown(name, "again");
    assert.deepEqual([later.issue, later.host], [issueOf(name), client]);
    assert.deepEqual(changes(name), ["deferred", "continued", "ended"]);
    gone(name, "ended");
  }
});

check("With the fix, a session resumed on the daemon keeps its run as it was, and the daemon's second unload ends it", () => {
  for (const name of ["daemon-head", "attach-head"]) {
    const daemon = firstEnd(name).host.pid;
    assert.equal(kept(name, "settled", daemon).length, 1);
    const later = shown(name, "again");
    assert.deepEqual([later.issue, later.host], [issueOf(name), daemon]);
    assert.deepEqual(changes(name), ["deferred", "unchanged", "deferred", "ended"]);
    gone(name, "ended");
  }
});

check("A resume with no launch options, started while the daemon still held the idle thread, made the daemon end that thread and start it again", () => {
  for (const name of ["attach-base", "attach-head"]) {
    const opened = one("terminal.start", (record) => record.name === `${name}-t2`).receiptTime;
    interval(`${name} client start to SessionEnd`, firstEnd(name).at - opened, 0, 10000);
    assert.equal(firstEnd(name).reason, "other");
    assert.equal(changes(name)[0], "deferred");
  }
});

check("A resume at another Worktree keeps nothing: the run ends, and the session is unbound there", () => {
  const name = "elsewhere-head";
  assert.equal(resumedStart(name).cwd, ISSUE_B);
  assert.equal(changes(name)[1], "ended");
  unbound(name, "settled", ISSUE_B);
  assert.equal(shown(name, "again"), null);
});

check("A resume after the window finds the run ended", () => {
  for (const name of ["late-head", "park-head"]) {
    interval(`${name} SessionEnd to SessionStart`, resumedStart(name).at - firstEnd(name).at, WINDOW, 60000);
    interval(`${name} exit to SessionStart`, resumedStart(name).at - outcome(name).exitedAt, 70000, 100000);
    gone(name, "settled");
    assert.equal(shown(name, "resume"), null);
    assert.equal(changes(name)[1], "ended");
  }
});

check("A client resumed inside the window published nothing until its first prompt, after the window, so its run was lost", () => {
  const name = "idle-head";
  const opened = one("terminal.start", (record) => record.name === `${name}-t2`).receiptTime;
  const end = firstEnd(name).at;
  interval("idle-head SessionEnd to client start", opened - end, 0, WINDOW - 1000);
  const start = resumedStart(name);
  interval("idle-head SessionEnd to SessionStart", start.at - end, WINDOW, 60000);
  const typed = one("terminal.type", (record) => record.name === `${name}-t2` && record.text.startsWith("SPIKE:")).receiptTime;
  assert.deepEqual(outcome(name).hooks.filter((hook) => hook.at >= opened && hook.at < typed), [], "no hook of the session's before its prompt");
  interval("idle-head prompt to SessionStart", start.at - typed, 0, 10000);
  gone(name, "settled");
  assert.equal(changes(name)[1], "ended");
});

// The Ended-Run Notices in the input of a label's model requests, and whether
// each came with that turn.
const requests = (label) => {
  const found = of("model.request").filter((record) => record.label === label);
  assert(found.length > 0, `${label}: the model was asked`);
  return found;
};
const told = (name, label) => {
  const [notice] = requests(label)[0].notices;
  assert(notice, `${label}: the model was told`);
  assert.deepEqual([notice.role, notice.turn], ["developer", true]);
  // The turn's later requests carry that one notice and no other.
  for (const request of requests(label)) assert.deepEqual(request.notices, [notice], label);
  const reference = outcome(name).probes.first.stdout.match(/^started work on (\S+) \(/)[1];
  assert(notice.text.includes(`run 'dashpot work start ${reference}'`));
  assert(notice.text.includes(` at ${ISSUE_A}, ended at `));
};
const untold = (label) => { for (const request of requests(label)) assert.deepEqual(request.notices, [], label); };

check("The first model request of a turn that began after the run ended carried one notice naming the Issue, in a developer message, from a resumed client and from the daemon", () => {
  told("late-head", "late-head-resume");
  told("park-head", "park-head-resume");
  told("idle-head", "idle-head-again");
});

check("A session resumed at another Worktree while its run was still being settled was told at its next turn", () => {
  untold("elsewhere-head-resume");
  told("elsewhere-head", "elsewhere-head-again");
});

check("A session whose own client ended its run was told when it was resumed on the daemon", () => {
  assert.equal(hooksOf("quit-head", "SessionStart")[2].host.daemon, true);
  untold("quit-head-resume");
  told("quit-head", "quit-head-again");
  assert.equal(shown("quit-head", "again"), null);
});

check("The notice was given once, and never to a session that kept its run", () => {
  for (const name of ["late-head", "park-head"]) {
    for (const request of requests(`${name}-again`)) assert.deepEqual(request.notices.map((notice) => notice.turn), [false], name);
  }
  for (const name of ["retry-head", "client-head", "daemon-head", "attach-head", "outlive-head"]) { untold(`${name}-resume`); untold(`${name}-again`); }
  untold("stop-head-resume");
});

check("A told session that ran `work start` held a new run on the same Issue, under the Host Process it resumed in, and that run ended with it", () => {
  for (const name of ["late-head", "park-head", "idle-head"]) {
    assert.deepEqual(outcome(name).probes.again.args.slice(0, 2), ["work", "start"]);
    assert.equal(outcome(name).probes.again.status, 0);
    const again = shown(name, "restarted");
    assert.deepEqual([again.issue, again.host], [issueOf(name), resumedStart(name).host.pid]);
    assert(again.startedAt > bound(name).startedAt);
    const [run, ...more] = view(name, "restarted");
    assert.equal(more.length, 0);
    assert.deepEqual([run.issueId, run.startedAt, run.orphaned], [issueOf(name), again.startedAt, false]);
    gone(name, "ended");
  }
});

check("A client resumed and closed again inside the window ended the run it had been handed", () => {
  const name = "quit-head";
  assert(hooksOf(name, "SessionEnd")[1].at - firstEnd(name).at < WINDOW);
  // The settler reports once it has watched the client a little longer, so
  // its record can follow the client's own end.
  const [first, ...later] = changes(name);
  // The last end is the reopened session's, which held no run.
  assert.deepEqual([first, later.sort()], ["deferred", ["continued", "ended", "unchanged"]]);
  gone(name, "ended");
  gone(name, "settled");
});

check("A session resumed in its own client kept its run although the daemon was stopped inside the window", () => {
  const name = "outlive-head";
  assert(outcome(name).goneAt - firstEnd(name).at < WINDOW);
  const client = resumedStart(name).host.pid;
  assert.equal(kept(name, "settled", client).length, 1);
  assert.equal(shown(name, "again").issue, issueOf(name));
  assert.deepEqual(changes(name), ["deferred", "continued", "ended"]);
  gone(name, "ended");
});

check("A daemon stopped inside the window after hosting the resume left its run an Orphaned Agent Run", () => {
  const name = "stop-head";
  assert(outcome(name).goneAt - firstEnd(name).at < WINDOW);
  kept(name, "settled", firstEnd(name).host.pid, true);
  assert.deepEqual(changes(name), ["deferred", "unchanged", "deferred", "unchanged"]);
});

for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`Measured: ${intervals.join("; ")}`);
if (drifted.length) console.log(`note - Dashpot modules changed since the run: ${drifted.join(", ")}`);
console.log(`${checks.length} claims verified`);
