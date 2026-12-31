// Independent verifier for the Issue #162 acceptance trace: checks each claim
// docs/agent-sessions.md and the harness reference make about Claude Code
// clients and supervised background sessions through Dashpot's shared runtime model
// against the recorded hook, shell, listing and observation evidence.
//
// Usage: node verify.mjs <trace.jsonl> [<idle trace.jsonl>] [expected version]
//        node verify.mjs <session-ends trace.jsonl.gz> [expected version]
//        node verify.mjs <background-Lead trace.jsonl.gz> [expected version]
//        node verify.mjs <attach-clients trace.jsonl.gz> [expected version]
//        node verify.mjs <language-server trace.jsonl> [expected version]
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";

// Traces recorded before #989 call a supervised background session a worker, in
// these record kinds and names and in one field; the checks read today's names.
const renamed = {
  "worker": "background-session",
  "worker.stop": "background-session.stop",
  "worker.unsupervised-kill": "background-session.unsupervised-kill",
  "two-workers-bound": "two-sessions-bound",
  "worker-stop-respawn": "stop-respawn",
};
const today = ({ worker, ...record }) => {
  for (const key of ["kind", "label", "name"]) if (Object.hasOwn(renamed, record[key])) record[key] = renamed[record[key]];
  return worker === undefined ? record : { background: worker, ...record };
};
const load = (file) => (file.endsWith(".gz") ? gunzipSync(readFileSync(file)) : readFileSync(file)).toString("utf8").trim().split("\n").map((line) => today(JSON.parse(line)));
const checks = [];
const check = (claim, test) => {
  try { test(); } catch (error) { console.error(`not ok - ${claim}`); throw error; }
  checks.push(claim);
};
const main = "$ROOT/repository";
const sibling = "$ROOT/repository.worktrees/sibling";
const nested = "$ROOT/repository/nested";
const managed = "$ROOT/repository/.claude/worktrees/managed";
// The one argument that is a release rather than a trace: the trace's
// environment and its replacement process's command line both name it.
const isRelease = (argument) => /^\d+\.\d+\.\d+$/.test(argument);
const expectedVersion = process.argv.slice(2).find(isRelease) ?? "2.1.358";

const evidence = (records) => {
  const hooks = records.filter((record) => record.kind === "hook");
  const observation = (label) => {
    const found = records.find((record) => record.kind === "observation" && record.label === label);
    assert(found, `observation ${label}`);
    assert.equal(found.error, null, `${label}: ${found.error}`);
    return found;
  };
  const runs = (label) => observation(label).runs.filter((run) => run.issueId)
    .map((run) => [run.issueId, run.observationTarget, run.orphaned]).sort();
  return { hooks, observation, runs };
};

const verifyEnvironment = (records, label) => {
  const environment = records.find((record) => record.kind === "environment");
  check(`${label}: pinned Claude Code release`, () => assert.equal(environment.version, `${expectedVersion} (Claude Code)`));
  check(`${label}: subscribed as \`dashpot integrate claude-code\` subscribes`, () => assert.deepEqual(environment.subscriptions, {
    events: ["SessionStart", "UserPromptSubmit", "Stop", "Interrupt", "StopFailure", "SubagentStart", "SubagentStop", "SessionEnd"],
    matched: [["PostToolUse", "EnterWorktree"], ["PostToolUse", "ExitWorktree"]],
  }));
  check(`${label}: every hook reached the real publisher, which succeeded`, () => {
    const hooks = records.filter((record) => record.kind === "hook");
    assert(hooks.length > 0);
    for (const hook of hooks) assert.equal(hook.publisher.status, 0, `${hook.event}: ${hook.publisher.stderr}`);
  });
  check(`${label}: no fixture process outlived the run`, () => {
    assert.deepEqual(records.find((record) => record.kind === "cleanup.remaining").pids, []);
  });
};

const verifyAcceptance = (records) => {
  verifyEnvironment(records, "acceptance");
  const { hooks, observation, runs } = evidence(records);
  const elsewhere = (label) => observation(label).diagnostics.filter((item) => item.code === "work-session-elsewhere");
  const shell = (label) => records.find((record) => record.kind === "command" && record.label === label && record.phase === "end");
  const turnHooks = (label) => {
    const turn = records.find((record) => record.kind === "turn" && record.label === label);
    const previous = records.filter((record) => record.kind === "turn" && record.receipt < turn.receipt).at(-1);
    return hooks.filter((record) => record.payload.session_id === turn.session && record.receipt < turn.receipt && record.receipt > (previous?.receipt ?? 0));
  };

  // A headless client: an unbound move carries nothing, a bound session's
  // run follows EnterWorktree and ExitWorktree(keep), and SessionEnd ends it.
  check("an unbound client's worktree tools carry nothing", () => {
    const moved = turnHooks("unbound-move").filter((record) => record.event === "PostToolUse");
    assert.deepEqual(moved.map((record) => [record.payload.tool_name, record.payload.cwd]), [["EnterWorktree", sibling], ["ExitWorktree", main]]);
    assert.deepEqual(runs("c1-unbound-moved"), []);
  });
  check("`work start` binds the client where it is", () => {
    assert.equal(shell("c1-start").dashpot.status, 0);
    assert.deepEqual(runs("c1-bound"), [["I_fixture_1", main, false]]);
  });
  check("EnterWorktree carries the client's run to the Worktree it enters", () => {
    assert.deepEqual(runs("c1-entered-sibling"), [["I_fixture_1", sibling, false]]);
    assert.deepEqual(elsewhere("c1-entered-sibling"), []);
    assert.equal(shell("c1-show-sibling").cwd, sibling);
    assert.match(shell("c1-show-sibling").dashpot.stdout, /issue-1 \(I_fixture_1\)/);
  });
  check("ExitWorktree(keep) carries it back", () => {
    assert.deepEqual(runs("c1-returned"), [["I_fixture_1", main, false]]);
    assert.match(shell("c1-show-returned").dashpot.stdout, /issue-1 \(I_fixture_1\)/);
  });
  check("a background sub-agent holds the session running after its parent's Stop", () => {
    assert.deepEqual(observation("c1-parent-settled-child-working").runs.map((run) => [run.issueId, run.state]), [["I_fixture_1", "running"]]);
    assert.deepEqual(observation("c1-child-finished").runs.map((run) => [run.issueId, run.state]), [["I_fixture_1", "waiting"]]);
  });
  check("a client's SessionEnd ends the run and removes every record of the session", () => {
    const end = hooks.filter((record) => record.event === "SessionEnd" && record.receipt < observation("c1-ended").receipt).at(-1);
    assert.equal(end.payload.cwd, main);
    assert.deepEqual(observation("c1-ended").runs, []);
    for (const files of Object.values(observation("c1-ended").stateFiles)) assert.deepEqual(files.filter((file) => file !== ".gitignore"), []);
  });

  // A persistent shell `cd` places the session but never carries its run.
  check("a persistent shell `cd` into a nested Worktree places the session there", () => {
    const stop = turnHooks("bind-2-cd").find((record) => record.event === "Stop");
    assert.equal(stop.payload.cwd, nested);
    assert.equal(shell("c2-show-nested").cwd, nested);
  });
  check("the run stays where `work start` put it, and observation says so", () => {
    assert.deepEqual(runs("c2-shell-in-nested"), [["I_fixture_2", main, false]]);
    const [diagnostic] = elsewhere("c2-shell-in-nested");
    assert(diagnostic.message.includes(nested) && diagnostic.message.includes("dashpot work sta"), diagnostic.message);
  });
  check("`work start` where the session now is switches the run there", () => {
    assert.match(shell("c2-start-nested").dashpot.stdout, /^switched from issue-2 at \$ROOT\/repository to issue-2 at \$ROOT\/repository\/nested/);
    assert.deepEqual(runs("c2-rebound-in-nested"), [["I_fixture_2", nested, false]]);
    assert.deepEqual(elsewhere("c2-rebound-in-nested"), []);
  });
  check("EnterWorktree refuses the Worktree a persistent `cd` already reached, so the run stays behind", () => {
    assert.deepEqual(runs("c4-shell-in-nested").filter(([issue]) => issue === "I_fixture_7"), [["I_fixture_7", main, false]]);
    const outcomes = records.filter((record) => record.kind === "model.request" && record.label === "enter-nested").at(-1).worktreeOutcomes;
    assert.deepEqual(outcomes.map((outcome) => [outcome.tool, outcome.isError]), [["EnterWorktree", true]]);
    assert.match(outcomes[0].text, /Cannot enter worktree: .* is the current working directory/);
    assert.deepEqual(turnHooks("enter-nested").filter((record) => record.event === "PostToolUse"), []);
    assert.deepEqual(runs("c4-entered-nested").filter(([issue]) => issue === "I_fixture_7"), [["I_fixture_7", main, false]]);
    assert(elsewhere("c4-entered-nested").some((item) => item.message.includes("issue-7")));
  });
  check("a client killed without SessionEnd leaves an Orphaned Agent Run", () => {
    assert.deepEqual(runs("c2-killed"), [["I_fixture_2", nested, true]]);
  });

  // ExitWorktree(remove).
  check("ExitWorktree(remove) deletes a Worktree EnterWorktree created, with the run in it", () => {
    const moved = turnHooks("managed-remove").filter((record) => record.event === "PostToolUse");
    assert.deepEqual(moved.map((record) => [record.payload.tool_name, record.toolInput.action ?? null, record.payload.cwd]),
      [["EnterWorktree", null, managed], ["ExitWorktree", "remove", main]]);
    assert.match(shell("c3-show-managed").dashpot.stdout, /issue-3 \(I_fixture_3\)/);
    assert.match(shell("c3-show-removed").dashpot.stdout, /^no active Issue work/);
    assert.deepEqual(observation("c3-removed").runs.filter((run) => run.issueId === "I_fixture_3"), []);
    assert.deepEqual(observation("c3-removed").stateFiles[managed], []);
  });
  check("ExitWorktree(remove) refuses a Worktree entered by path and publishes no PostToolUse", () => {
    const outcomes = records.filter((record) => record.kind === "model.request" && record.label === "path-remove").at(-1).worktreeOutcomes;
    assert.deepEqual(outcomes.map((outcome) => [outcome.tool, outcome.isError]), [["EnterWorktree", null], ["ExitWorktree", true], ["ExitWorktree", null]]);
    assert.match(outcomes[1].text, /not the owner of the worktree/);
    const moved = turnHooks("path-remove").filter((record) => record.event === "PostToolUse");
    assert.deepEqual(moved.map((record) => record.toolInput.action ?? "enter"), ["enter", "keep"]);
    assert.equal(records.find((record) => record.kind === "disposable").exists, true);
  });

  // Supervised background sessions.
  const background = (name) => records.find((record) => record.kind === "background-session" && record.name === name);
  const w1 = background("fixture-w1");
  const w2 = background("fixture-w2");
  check("two background sessions under one supervisor hold their own runs, one carried by EnterWorktree", () => {
    assert.notEqual(w1.pid, w2.pid);
    assert.deepEqual(runs("two-sessions-bound").filter(([issue]) => issue !== "I_fixture_2"), [["I_fixture_1", sibling, false], ["I_fixture_4", main, false]]);
    const bound = observation("two-sessions-bound").runs.filter((run) => run.issueId === "I_fixture_4" || run.issueId === "I_fixture_1");
    assert.deepEqual(bound.map((run) => run.processOrSession).sort(), [`claude-code pid ${w1.pid}`, `claude-code pid ${w2.pid}`].sort());
  });
  const replacementStart = hooks.find((record) => record.event === "SessionStart" && record.payload.session_id === w1.sessionId && record.payload.source === "resume");
  check("a SIGKILLed background session is started again in a new process whose SessionStart reports the launch directory", () => {
    assert.notEqual(Number(replacementStart.env.CLAUDE_PID), w1.pid);
    assert.equal(replacementStart.payload.cwd, main);
    const probe = records.find((record) => record.kind === "replacement" && record.label === "started");
    assert.equal(probe.cwd, sibling);
    assert(probe.cmdline.includes(`/claude/versions/${expectedVersion} --resume `), probe.cmdline);
  });
  check("until its next turn the run is orphaned and the other session's is untouched", () => {
    assert.deepEqual(runs("w1-replaced").filter(([issue]) => issue !== "I_fixture_2"), [["I_fixture_1", sibling, true], ["I_fixture_4", main, false]]);
  });
  check("the replacement's next turn continues the run where its predecessor left it", () => {
    const prompt = hooks.find((record) => record.event === "UserPromptSubmit" && record.payload.session_id === w1.sessionId && record.receipt > replacementStart.receipt);
    assert.equal(prompt.payload.cwd, sibling);
    assert.match(prompt.publisher.stdout, /still holds Issue work on issue-1/);
    assert.deepEqual(runs("w1-replaced-turn").filter(([issue]) => issue === "I_fixture_1"), [["I_fixture_1", sibling, false]]);
    assert.equal(observation("w1-replaced-turn").runs.find((run) => run.issueId === "I_fixture_1").processOrSession, `claude-code pid ${replacementStart.env.CLAUDE_PID}`);
  });
  check("replacing the supervisor leaves both sessions and their runs as they were", () => {
    const before = runs("w1-replaced-turn");
    assert.deepEqual(runs("supervisor-stopped"), before);
    assert.deepEqual(runs("supervisor-replaced"), before);
    const scenario = records.find((record) => record.kind === "scenario" && record.name === "supervisor-replacement").receipt;
    const next = records.find((record) => record.kind === "scenario" && record.name === "stop-respawn").receipt;
    assert.deepEqual(hooks.filter((record) => record.receipt > scenario && record.receipt < next && [w1.sessionId, w2.sessionId].includes(record.payload.session_id)), []);
    const listed = records.find((record) => record.kind === "processes" && record.label === "supervisor-replaced").processes.map((entry) => entry.pid);
    assert(listed.includes(w2.pid) && listed.includes(Number(replacementStart.env.CLAUDE_PID)));
  });
  check("`claude stop` publishes SessionEnd, whose settler ends the session's run; its later respawn finds none", () => {
    const stop = records.find((record) => record.kind === "background-session.stop" && record.background === "w2");
    assert.deepEqual(stop.hooks, [["SessionEnd", true, "other"]]);
    assert.deepEqual(runs("w2-stopping").filter(([issue]) => issue === "I_fixture_4"), [["I_fixture_4", main, true]]);
    assert.deepEqual(runs("w2-stopped").filter(([issue]) => issue === "I_fixture_4"), []);
    assert.deepEqual(runs("w2-respawned").filter(([issue]) => issue === "I_fixture_4"), []);
    assert(observation("w2-respawned").runs.some((run) => run.processOrSession === `${w2.sessionId} hook` && run.issueId === null));
  });
  check("a replacement stopped before any turn ends the orphaned run it holds", () => {
    assert.deepEqual(runs("w1-replaced-again").filter(([issue]) => issue === "I_fixture_1"), [["I_fixture_1", sibling, true]]);
    const stop = records.find((record) => record.kind === "background-session.stop" && record.background === "w1");
    assert.deepEqual(stop.hooks, [["SessionEnd", true, "other"]]);
    const end = hooks.filter((record) => record.event === "SessionEnd" && record.payload.session_id === w1.sessionId).at(-1);
    assert.equal(end.payload.cwd, sibling);
    assert.deepEqual(runs("w1-stopping").filter(([issue]) => issue === "I_fixture_1"), [["I_fixture_1", sibling, true]]);
    assert.deepEqual(runs("w1-stopped").filter(([issue]) => issue === "I_fixture_1"), []);
  });
  const w5 = background("fixture-w5");
  check("a background session killed while no supervisor runs is listed failed, publishes nothing, and leaves its run orphaned", () => {
    assert.deepEqual(records.find((record) => record.kind === "background-session.unsupervised-kill").hooks, []);
    const listed = records.find((record) => record.kind === "agents" && record.label === "w5-killed").agents.find((entry) => entry.id === w5.id);
    assert.equal(listed.state, "failed");
    assert.equal(listed.pid, undefined);
    assert.deepEqual(runs("w5-killed").filter(([issue]) => issue === "I_fixture_6"), [["I_fixture_6", main, true]]);
  });
  check("`claude respawn` after that exit runs a claimed spare whose SessionStart continues the run", () => {
    const respawned = records.find((record) => record.kind === "respawned");
    assert.match(respawned.cmdline, /^claude bg-spare --bg-spare /);
    const start = hooks.find((record) => record.event === "SessionStart" && record.payload.session_id === w5.sessionId && record.payload.source === "resume");
    assert.equal(Number(start.env.CLAUDE_PID), respawned.pid);
    assert.equal(start.payload.cwd, main);
    assert.match(start.publisher.stdout, /still holds Issue work on issue-6/);
    for (const label of ["w5-respawned", "w5-respawned-turn"]) {
      const run = observation(label).runs.find((entry) => entry.issueId === "I_fixture_6");
      assert.deepEqual([run.orphaned, run.processOrSession, run.observationTarget], [false, `claude-code pid ${respawned.pid}`, main]);
    }
    const since = (label) => shell(label).dashpot.stdout.match(/issue-6 \(I_fixture_6\) since (\S+)/)[1];
    assert.equal(since("w5-show-respawned"), since("w5-show"));
  });
};

const verifyIdle = (records) => {
  verifyEnvironment(records, "idle");
  const { hooks, observation, runs } = evidence(records);
  const shell = (label) => records.find((record) => record.kind === "command" && record.label === label && record.phase === "end");
  const listed = (label) => records.find((record) => record.kind === "agents" && record.label === label).agents;
  const w4 = records.find((record) => record.kind === "background-session" && record.name === "fixture-w4");
  const outcome = records.find((record) => record.kind === "idle.outcome");
  check("idle: the supervisor retired the bound session about an hour after its last turn", () => {
    assert.equal(outcome.retired, true);
    const retired = records.find((record) => record.kind === "idle.poll" && !record.alive).receiptTime;
    const minutes = (retired - outcome.hooks.at(-1)[2]) / 60000;
    assert(minutes > 55 && minutes < 70, `retired after ${minutes} minutes`);
    assert.deepEqual(listed("w4-idle").map((agent) => [agent.id, agent.state, agent.pid]), [[w4.id, "done", undefined]]);
  });
  check("idle: retirement publishes no hook and leaves the run orphaned", () => {
    assert.deepEqual(outcome.hooks.map(([event]) => event), ["SessionStart", "UserPromptSubmit", "Stop"]);
    assert.deepEqual(runs("w4-idle"), [["I_fixture_5", main, true]]);
  });
  check("idle: attaching respawns the session, whose SessionStart continues the run", () => {
    const [attached] = listed("w4-attached");
    assert.notEqual(attached.pid, w4.pid);
    const start = hooks.find((record) => record.event === "SessionStart" && record.payload.session_id === w4.sessionId && record.payload.source === "resume");
    assert.equal(Number(start.env.CLAUDE_PID), attached.pid);
    assert.equal(start.payload.cwd, main);
    assert.match(start.publisher.stdout, /still holds Issue work on issue-5/);
    const run = observation("w4-attached").runs.find((entry) => entry.issueId === "I_fixture_5");
    assert.deepEqual([run.orphaned, run.processOrSession, run.observationTarget], [false, `claude-code pid ${attached.pid}`, main]);
    const since = (label) => shell(label).dashpot.stdout.match(/issue-5 \(I_fixture_5\) since (\S+)/)[1];
    assert.equal(since("w4-show-after"), since("w4-show"));
  });
};

// The session-ends run (#530): which ends the supervisor answers with a new
// process, how long that takes, and what the publisher's settler does.
const verifySessionEnds = (records) => {
  verifyEnvironment(records, "session ends");
  const { runs } = evidence(records);
  const settleWindow = 30000;
  const ended = (name) => {
    const found = records.find((record) => record.kind === "end.followed" && record.name === name);
    assert(found, `end ${name}`);
    return found;
  };
  const hook = (name, event) => ended(name).hooks.find((record) => record.event === event);
  const changes = (name) => ended(name).endOutcomes.map((outcome) => outcome.change);
  const last = (name) => ended(name).timeline.at(-1).runs.map((run) => run.orphaned);
  const shell = (label) => records.find((record) => record.kind === "command" && record.label === label && record.phase === "end");
  const settled = (name) => {
    const [deferred, settlement] = ended(name).endOutcomes;
    assert.notEqual(deferred.process, settlement.process, `${name}: the settler records its own process`);
    return Date.parse(settlement.time) - Date.parse(deferred.time);
  };
  const terminated = ["term", "busy", "moved", "ptyhost", "attached"];
  const killed = ["kill", "abort", "segv"];
  check("SIGTERM, and the PTY host's death, publish `SessionEnd` `other`, and the supervisor starts the session again", () => {
    for (const name of terminated) {
      assert.equal(hook(name, "SessionEnd").detail, "other", name);
      assert.equal(hook(name, "SessionStart").detail, "resume", name);
      assert.notEqual(hook(name, "SessionStart").pid, hook(name, "SessionEnd").pid, name);
    }
  });
  check("SIGKILL and a crash publish no `SessionEnd`, and the supervisor starts the session again", () => {
    for (const name of killed) {
      assert.equal(hook(name, "SessionEnd"), undefined, name);
      assert.equal(hook(name, "SessionStart").detail, "resume", name);
    }
  });
  const rounds = (name) => records.filter((record) => record.kind === "repeated.round" && record.name === name);
  const gaps = [...terminated.map((name) => hook(name, "SessionStart").ms - hook(name, "SessionEnd").ms),
    ...["spaced", "quick"].flatMap(rounds).filter((round) => round.came)
      .map(({ hooks }) => hooks.find((record) => record.event === "SessionStart").ms - hooks.find((record) => record.event === "SessionEnd").ms)];
  check(`every respawn came ${Math.min(...gaps)} to ${Math.max(...gaps)} ms after its \`SessionEnd\`, at least 10 s inside the settler's window`, () => {
    assert(Math.min(...gaps) > 5000 && Math.max(...gaps) < settleWindow - 10000, String(gaps));
  });
  check("a respawned session's run is deferred, left by the settler, and continued with its Issue Binding", () => {
    for (const name of terminated) {
      assert.deepEqual(changes(name), ["deferred", "unchanged"], name);
      if (name !== "moved") assert.deepEqual(last(name), [false], name);
    }
    for (const name of ["term", "busy", "moved", "ptyhost", ...killed, "returned", "spaced"]) {
      // `work show` lists every run at the Worktree; the session's own names its process.
      const since = (label) => shell(label).dashpot.stdout.match(new RegExp(`claude-code pid ${shell(label).env.CLAUDE_PID}: (issue-\\d+) \\((I_fixture_\\d+)\\) since (\\S+)`)).slice(1);
      assert.deepEqual(since(`${name}-show-after`), since(`${name}-show`), name);
    }
  });
  check("a session respawned away from its run's Worktree leaves it orphaned until its next turn there", () => {
    assert.equal(hook("moved", "SessionEnd").cwd, sibling);
    assert.equal(hook("moved", "SessionStart").cwd, main);
    assert.deepEqual(last("moved"), [true]);
    const own = ended("moved").issueId;
    assert.deepEqual(runs("one-end-each-after").filter(([id]) => id === own), [[own, sibling, false]]);
  });
  check("a session signalled as soon as it is up is given up on after its third quick exit, and its run ends", () => {
    assert.deepEqual(rounds("spaced").map((round) => round.came), [true, true, true, true, true]);
    const quick = rounds("quick");
    assert.equal(quick.at(-1).came, false);
    assert(quick.length < 6);
    assert.deepEqual(quick.at(-1).runs, []);
    const { id } = records.find((record) => record.kind === "background-session" && record.name === "fixture-quick");
    const settled = records.find((record) => record.kind === "supervisor.settled").lines.filter((line) => line.includes(` ${id} `));
    assert.match(settled.at(-1), /\(crashed\): exit 143 within 5s of spawn ×3$/);
  });
  const genuine = ["stop", "typedstop", "clear", "unsupervised", "daemon"];
  check("a stopped, cleared or unsupervised background session does not return, and its settler ends its run one window later", () => {
    for (const name of genuine) {
      assert.equal(hook(name, "SessionEnd").detail, ({ clear: "clear", typedstop: "prompt_input_exit" })[name] ?? "other", name);
      assert.equal(hook(name, "SessionStart"), undefined, name);
      assert.deepEqual(changes(name), ["deferred", "ended"], name);
      const waited = settled(name);
      assert(waited >= settleWindow && waited < settleWindow + 5000, `${name}: ${waited}`);
      assert.deepEqual(last(name), [], name);
    }
  });
  check("`claude stop` then `claude respawn` inside the window keeps the run", () => {
    assert.deepEqual(changes("returned"), ["deferred", "unchanged"]);
    assert.deepEqual(last("returned"), [false]);
  });
  check("`/exit` in an attached client ends nothing", () => {
    assert.deepEqual(ended("exit").hooks, []);
    assert.deepEqual(last("exit"), [false]);
  });
  const clients = ["headless", "versioned", "resumed", "terminal"];
  check("a terminal, a headless client and the versioned executable a person runs end their run at once", () => {
    for (const name of clients) {
      assert.deepEqual(changes(name).slice(-1), ["ended"], name);
      assert(!changes(name).includes("deferred"), name);
      assert.deepEqual(last(name), [], name);
    }
  });
  const ancestry = (record) => record.ancestry ?? [];
  const ofSession = (session, event) => records.findLast((record) => record.kind === "hook" && record.payload.session_id === session && record.event === event);
  const host = (record) => ancestry(record).findIndex((entry) => entry.pid === Number(record.env.CLAUDE_PID));
  const hosted = (record) => ancestry(record)[host(record) + 1]?.cmdline.startsWith("claude bg-pty-host --bg-pty-host ");
  check("only a background session is the child of a PTY host, whatever its arguments or `CLAUDE_JOB_DIR`", () => {
    for (const name of [...terminated, ...killed, "stop"]) assert.equal(hosted(ofSession(ended(name).session, "SessionStart")), true, name);
    for (const name of clients) assert.equal(hosted(ofSession(ended(name).session, "SessionStart")), false, name);
    const nestedSessions = ["ends-nested-launcher", "ends-nested-versioned"].map((label) => records.find((record) => record.kind === "command" && record.label === label).env.CLAUDE_CODE_SESSION_ID);
    for (const session of nestedSessions) assert.equal(hosted(ofSession(session, "SessionStart")), false, "nested");
  });
};

// The background-Lead run (#937): what becomes of a background session, its sub-agent and
// what Dashpot shows of both when the session's own turn has ended, and when its
// process ends.
const verifyBackgroundLead = (records) => {
  verifyEnvironment(records, "background Lead");
  const { hooks } = evidence(records);
  const minute = 60000;
  const commands = (label, phase) => records.filter((record) => record.kind === "command" && record.phase === phase && (label instanceof RegExp ? label.test(record.label) : record.label === label));
  const requests = (label) => records.filter((record) => record.kind === "model.request" && record.label === label);
  const own = (session) => hooks.filter((record) => record.payload.session_id === session);
  const pidOf = (record) => Number(record.env.CLAUDE_PID);
  const background = (name) => records.find((record) => record.kind === "background-session" && record.name === name);
  const steps = (label, phase) => commands(new RegExp(`^${label}-\\d+$`), phase);
  const listing = ({ runs: [run, ...rest] }) => {
    assert.deepEqual(rest, []);
    return { at: run.observationTarget, state: run.state, orphaned: run.orphaned, pid: Number(run.processOrSession.match(/^claude-code pid (\d+)$/)?.[1]), workers: run.workers.map(({ workerId, issueId, state, listed }) => [workerId, issueId, state, listed]) };
  };
  const leadIssues = { killed: 1, terminated: 2, many: 3, one: 4 };
  // A Lead's one Worker: the sub-agent it started, assigned its own Issue.
  const workersOf = (name, session, state, listed) => [[own(session).find((record) => record.event === "SubagentStart").payload.agent_id, `I_fixture_${leadIssues[name] + 5}`, state, listed]];
  const working = (name, session) => workersOf(name, session, "running", true);
  const notWorking = (name, session) => workersOf(name, session, null, false);

  check("background Lead: one supervisor served the whole run", () => {
    assert.equal(records.find((record) => record.kind === "supervisor.log").lines.filter((line) => line.includes("control socket bound at")).length, 1);
  });

  // The process that runs the session and its sub-agent ends.
  const ends = ["killed", "terminated"].map((name) => ({ name, ...records.find((record) => record.kind === "lead.signalled" && record.name === name),
    before: records.find((record) => record.kind === "lead.before" && record.name === name), child: `lead-${name}-child` }));
  const returned = (end) => end.hooks.find((hook) => hook.event === "SessionStart");
  const agentOf = (end) => own(end.session).find((record) => record.event === "SubagentStart").payload.agent_id;
  check("process ends: its supervisor starts the session again in a new process 5 to 20 s after SIGKILL or SIGTERM", () => {
    assert.deepEqual(ends.map((end) => end.signal), ["SIGKILL", "SIGTERM"]);
    for (const end of ends) {
      assert.equal(returned(end).detail, "resume", end.name);
      assert.notEqual(returned(end).pid, end.pid, end.name);
      const waited = returned(end).at - end.actedAt;
      assert(waited > 5000 && waited < 20000, `${end.name}: ${waited}`);
    }
    assert.equal(ends[0].hooks[0].event, "SessionStart");
    assert.deepEqual([ends[1].hooks[0].event, ends[1].hooks[0].detail], ["SessionEnd", "other"]);
  });
  check("process ends: the new process starts the same sub-agent again at once, with no prompt, and it finishes its work", () => {
    for (const end of ends) {
      const again = end.hooks.find((hook) => hook.event === "SubagentStart");
      assert.deepEqual([again.agentId, again.pid], [agentOf(end), returned(end).pid], end.name);
      assert(again.at - returned(end).at < 2000, end.name);
      assert(!end.hooks.some((hook) => hook.event === "UserPromptSubmit" && hook.at < again.at), end.name);
      assert.deepEqual(steps(end.child, "start").map((record) => record.label), Array.from({ length: 9 }, (_, index) => `${end.child}-${index + 1}`), end.name);
      assert(steps(end.child, "start").slice(2).every((record) => Number(record.env.CLAUDE_PID) === returned(end).pid), end.name);
      assert.equal(steps(end.child, "end").at(-1).label, `${end.child}-9`, end.name);
    }
  });
  check("process ends: the sub-agent is told that its command was interrupted with its outcome unknown (SIGKILL), or was killed (SIGTERM)", () => {
    const told = [/Tool call interrupted: the session ended before this call's result was recorded, so its outcome is unknown/, /This command was cut off: it was killed while Claude Code was shutting down/];
    for (const [index, end] of ends.entries()) {
      assert.equal(end.before.command, `${end.child}-2`, end.name);
      const { failures } = requests(end.child).find((record) => record.step === 2);
      assert.equal(failures.length, 1, end.name);
      assert.match(failures[0], told[index], end.name);
    }
  });
  check("process ends: SIGTERM ends that command, while after SIGKILL it runs on to its end beside the sub-agent's next one", () => {
    const [killed, terminated] = ends;
    const finish = commands(`${killed.child}-2`, "end")[0];
    assert(finish.receiptTime > commands(`${killed.child}-3`, "start")[0].receiptTime);
    assert.deepEqual(commands(`${terminated.child}-2`, "end"), []);
    assert.equal(terminated.timeline.find((poll) => poll.ms > 3000).commandAlive, false);
  });
  check("process ends: Dashpot shows the run orphaned and the Worker not working until the session is back, then both as before", () => {
    for (const end of ends) {
      assert.deepEqual(listing(end.before), { at: main, state: "running", orphaned: false, pid: end.pid, workers: working(end.name, end.session) }, end.name);
      const back = returned(end).at - end.actedAt;
      const stop = end.hooks.find((hook) => hook.event === "SubagentStop").at - end.actedAt;
      // A listing takes a moment to read, so those next to a change are left out.
      const between = (from, to) => end.timeline.filter((poll) => poll.ms > from + 2000 && poll.ms < to - 2000).map(listing);
      const gone = between(0, back);
      const resumed = between(back, stop);
      assert(gone.length > 0 && resumed.length > 20, `${end.name}: ${gone.length}, ${resumed.length}`);
      for (const seen of gone) assert.deepEqual(seen, { at: main, state: "unknown", orphaned: true, pid: end.pid, workers: notWorking(end.name, end.session) }, end.name);
      for (const seen of resumed) assert.deepEqual(seen, { at: main, state: "running", orphaned: false, pid: returned(end).pid, workers: working(end.name, end.session) }, end.name);
    }
  });
  // The run a woken Lead's `work show` names is the one its `work start` made.
  const showsRun = (name, label, pid, issue) => {
    const show = commands(label, "end").at(-1).dashpot;
    assert.equal(show.status, 0, name);
    const since = (text) => text.match(new RegExp(`claude-code pid ${pid}: issue-${issue} \\(I_fixture_${issue}\\) since (\\S+)`))?.[1];
    const started = commands(`lead-${name}-start`, "end")[0].receiptTime - Date.parse(since(show.stdout));
    assert(started >= 0 && started < 5000, `${name}: ${started}, ${show.stdout}`);
  };
  check("process ends: the sub-agent's end wakes the session, which still holds its Issue work", () => {
    for (const [index, end] of ends.entries()) {
      const stop = end.hooks.findIndex((hook) => hook.event === "SubagentStop");
      assert.deepEqual(end.hooks.slice(stop + 1).map((hook) => [hook.event, hook.pid]), [["UserPromptSubmit", returned(end).pid], ["Stop", returned(end).pid]], end.name);
      assert.deepEqual(requests(`lead-${end.name}-woken`)[0].notices, ["completed"], end.name);
      showsRun(end.name, `lead-${end.name}-show-woken`, returned(end).pid, index + 1);
    }
  });

  // The session's own turn ends while its sub-agent has work.
  const scenario = records.find((record) => record.kind === "scenario" && record.name === "lead-outlives-turn");
  const outcome = records.find((record) => record.kind === "lead.outcome").sessions;
  const polls = records.filter((record) => record.kind === "lead.poll");
  const pollsOf = (name) => polls.map((poll) => ({ at: poll.receiptTime, ...poll.sessions[name] }));
  const eventsOf = (name, event) => outcome[name].hooks.filter((hook) => hook.event === event);
  const minutesSince = (from, to) => (to - from) / minute;
  check("own turn over: the machine did not sleep during the run", () => {
    const clocks = records.filter((record) => record.monotonicMs !== undefined);
    const apart = (record) => record.uptimeMs - record.monotonicMs;
    const wall = (record) => record.receiptTime - record.monotonicMs;
    for (const record of clocks) {
      assert(Math.abs(apart(record) - apart(clocks[0])) < 1000, `slept ${apart(record) - apart(clocks[0])} ms`);
      assert(Math.abs(wall(record) - wall(clocks[0])) < 5000, `the clock moved ${wall(record) - wall(clocks[0])} ms`);
    }
    assert(polls.every((poll, index) => index === 0 || poll.receiptTime - polls[index - 1].receiptTime < 45000));
  });
  // Every client the runner attached between two receipts, whatever for.
  const clients = (from, to) => records.filter((record) => ["attach", "terminal"].includes(record.kind) && record.receipt > from && record.receipt < to);
  check("process ends: no client was attached until each case had been followed to its end", () => {
    const cases = new Map(ends.map((end) => [background(`fixture-lead-${end.name}`).id, end]));
    // The two cases run side by side, so a client of one may precede the other's end.
    for (const client of clients(0, scenario.receipt)) assert(client.kind === "attach" && client.receipt > cases.get(client.job)?.receipt, `${client.kind} ${client.label}`);
    for (const [job, end] of cases) assert(clients(end.receipt, scenario.receipt).some((client) => client.job === job), end.name);
  });
  check("own turn over: no client was attached to any of the three sessions", () => {
    assert.deepEqual(clients(scenario.receipt, polls.at(-1).receipt), []);
  });
  const idleGone = pollsOf("idle").find((poll) => !poll.alive);
  check("own turn over: the same supervisor retired an idle session about an hour after its last turn, with no hook", () => {
    assert.deepEqual(outcome.idle.hooks.map((hook) => hook.event), ["SessionStart", "UserPromptSubmit", "Stop"]);
    const waited = minutesSince(eventsOf("idle", "Stop")[0].at, idleGone.at);
    assert(waited > 55 && waited < 70, `retired after ${waited} minutes`);
    assert.deepEqual(listing(idleGone), { at: main, state: "unknown", orphaned: true, pid: background("fixture-w4").pid, workers: [] });
    const retired = records.find((record) => record.kind === "supervisor.log").lines.filter((line) => line.includes(" bg retire "));
    assert.equal(retired.length, 1);
    assert.match(retired[0], new RegExp(` bg retire ${background("fixture-w4").id}: idle-prompt, idle 6[012]m$`));
  });
  const childWork = (name) => {
    const started = steps(`lead-${name}-child`, "start");
    const ended = steps(`lead-${name}-child`, "end");
    assert.deepEqual(ended.map((record) => record.label), started.map((record) => record.label));
    return { started, ended, minutes: minutesSince(started[0].receiptTime, ended.at(-1).receiptTime) };
  };
  check("many short commands: the sub-agent worked in the foreground for 75 minutes after the session's own turn ended", () => {
    const { started, ended, minutes } = childWork("many");
    assert.equal(started.length, 75);
    assert(minutes >= 75, String(minutes));
    started.slice(1).forEach((record, index) => assert(record.receiptTime - ended[index].receiptTime < 5000, record.label));
    assert(requests("lead-many-child").every((record) => record.movedAfter === undefined));
    assert(minutesSince(eventsOf("many", "Stop")[0].at, ended.at(-1).receiptTime) >= 75);
    assert.deepEqual([eventsOf("many", "SubagentStart").length, eventsOf("many", "SubagentStop").length], [1, 1]);
  });
  check("many short commands: the session kept its process throughout, past the time the idle one was retired", () => {
    assert(pollsOf("many").every((poll) => poll.alive));
    assert(outcome.many.hooks.every((hook) => hook.pid === outcome.many.pid));
    assert(minutesSince(idleGone.at, eventsOf("many", "SubagentStop")[0].at) > 10);
  });
  const wokenBy = (name, stop) => {
    const after = outcome[name].hooks.slice(outcome[name].hooks.indexOf(stop) + 1);
    assert.deepEqual(after.slice(0, 2).map((hook) => hook.event), ["UserPromptSubmit", "Stop"], name);
    assert(after[0].at - stop.at < 5000, name);
  };
  check("many short commands: the sub-agent's end woke the session, which still held its Issue work", () => {
    wokenBy("many", eventsOf("many", "SubagentStop")[0]);
    assert.deepEqual(requests("lead-many-woken")[0].notices, ["completed"]);
    showsRun("many", "lead-many-show-woken", outcome.many.pid, 3);
  });
  check("many short commands: Dashpot kept the run and listed the Worker as working at every poll until the sub-agent stopped", () => {
    const stop = eventsOf("many", "SubagentStop")[0].at;
    const during = pollsOf("many").filter((poll) => poll.at < stop);
    assert(during.length > 100, String(during.length));
    for (const poll of during) assert.deepEqual(listing(poll), { at: main, state: "running", orphaned: false, pid: outcome.many.pid, workers: working("many", background("fixture-lead-many").sessionId) });
    assert.deepEqual(listing(pollsOf("many").at(-1)), { at: main, state: "waiting", orphaned: false, pid: outcome.many.pid, workers: notWorking("many", background("fixture-lead-many").sessionId) });
    for (const seen of pollsOf("many").map(listing)) assert.deepEqual([seen.at, seen.orphaned], [main, false]);
  });
  check("one long command: Claude Code moved it to the background after 180 s, and the sub-agent stopped and woke the session", () => {
    const { started, minutes } = childWork("one");
    assert.equal(started.length, 1);
    assert(minutes > 74.9, String(minutes));
    assert(requests("lead-one-child").some((record) => /^18[0-2]s$/.test(record.movedAfter)));
    const [first] = eventsOf("one", "SubagentStop");
    const waited = first.at - started[0].receiptTime;
    assert(waited > 179000 && waited < 190000, String(waited));
    wokenBy("one", first);
    assert.deepEqual(requests("lead-one-woken")[0].notices, ["completed"]);
  });
  check("one long command: with no turn running the session kept its process for over 70 minutes, past the hour, while the command ran", () => {
    assert(pollsOf("one").every((poll) => poll.alive));
    assert(outcome.one.hooks.every((hook) => hook.pid === outcome.one.pid));
    // The second Stop, and the hook that comes next, is the sub-agent's second start.
    const hooksOfOne = own(background("fixture-lead-one").sessionId);
    const stop = hooksOfOne.filter((record) => record.event === "Stop")[1];
    const next = hooksOfOne[hooksOfOne.indexOf(stop) + 1];
    assert.deepEqual([next.event, next.receipt], ["SubagentStart", hooksOfOne.filter((record) => record.event === "SubagentStart")[1].receipt]);
    assert(minutesSince(stop.receiptTime, next.receiptTime) > 70);
    // Nor was the model asked for a turn's next step, which a turn needs with or without a hook.
    // The requests left out offer it no tool: Claude Code makes them itself once a turn is over.
    assert.deepEqual(records.filter((record) => record.receipt > stop.receipt && record.receipt < next.receipt
      && record.kind === "model.request" && record.label?.startsWith("lead-one") && record.available !== false).map((record) => record.label), []);
  });
  check("one long command: its end started the same sub-agent again, whose end woke the session again", () => {
    const [first, again] = eventsOf("one", "SubagentStart");
    const end = steps("lead-one-child", "end")[0].receiptTime;
    assert.equal(again.agentId, first.agentId);
    assert(again.at - end > 0 && again.at - end < 5000, String(again.at - end));
    const stops = eventsOf("one", "SubagentStop");
    assert.equal(stops.length, 2);
    wokenBy("one", stops[1]);
    const woken = requests("lead-one-woken").filter((record) => record.receiptTime >= stops[1].at);
    assert(woken.length > 0);
    for (const request of woken) assert.deepEqual(request.notices, ["completed"]);
    showsRun("one", "lead-one-show-woken", outcome.one.pid, 4);
  });
  check("one long command: Dashpot kept the run throughout, waiting and with the Worker not working while the command ran in the background", () => {
    const [stop, back] = [eventsOf("one", "Stop")[1].at, eventsOf("one", "SubagentStart")[1].at];
    // A poll takes a moment to read, so one that may have begun before the stop is left out.
    const meanwhile = pollsOf("one").filter((poll) => poll.at > stop + 10000 && poll.at < back);
    assert(meanwhile.length > 100, String(meanwhile.length));
    for (const poll of meanwhile) assert.deepEqual(listing(poll), { at: main, state: "waiting", orphaned: false, pid: outcome.one.pid, workers: notWorking("one", background("fixture-lead-one").sessionId) });
    for (const seen of pollsOf("one").map(listing)) assert.deepEqual([seen.at, seen.orphaned], [main, false]);
  });
};

// The attach-clients run (#702): what several `claude attach` clients on one
// bound background session change, looked at after each step.
const verifyAttachClients = (records) => {
  verifyEnvironment(records, "attach clients");
  const { hooks, observation } = evidence(records);
  const { id, sessionId, pid } = records.find((record) => record.kind === "background-session" && record.name === "fixture-shared");
  const looks = records.filter((record) => record.kind === "clients");
  const look = (label) => looks.find((record) => record.label === label);
  const own = hooks.filter((record) => record.payload.session_id === sessionId);
  const typed = (turn, client) => records.find((record) => record.kind === "typed" && record.turn === turn && (!client || record.client === client));
  const command = (label, phase) => records.find((record) => record.kind === "command" && record.label === label && record.phase === phase);
  const attachedAt = (label) => Object.entries(look(label).clients)
    .filter(([, { process }]) => process?.cmdline === `$ROOT/bin/claude attach ${id}`).map(([name]) => name);
  const between = (from, to) => hooks.filter((record) => record.receipt > from.receipt && record.receipt < to.receipt);
  const live = looks.map((record) => record.label).filter((label) => !["stopping", "stopped"].includes(label));
  // What a client's own process published, attached or not.
  const fromClient = (name) => hooks.filter((record) => record.ancestry.some((entry) => entry.pid === look(`${name}-attached`).clients[name].pid));
  // The clients that left by `/exit`: the only one the session had had, and
  // one of two.
  const left = ["only", "a"];

  check("two clients were attached at once, each in its own process, and stayed attached through every turn", () => {
    const { a, b } = look("b-attached").clients;
    assert.notEqual(a.pid, b.pid);
    for (const label of ["b-attached", "shared-from-a", "shared-from-b", "shared-queued"]) {
      assert.deepEqual(attachedAt(label), ["a", "b"], label);
      assert.deepEqual([look(label).clients.a.process.pid, look(label).clients.b.process.pid], [a.pid, b.pid], label);
    }
  });
  check("a turn typed in any client ran in the session's one process, and every attached terminal showed its answer", () => {
    for (const [turn, client, terminals] of [["shared-from-a", "a", ["a", "b"]], ["shared-from-b", "b", ["a", "b"]], ["shared-queued", "b", ["a", "b"]], ["shared-b-alone", "b", ["b"]], ["shared-from-c", "c", ["c"]]]) {
      assert.equal(typed(turn).client, client, turn);
      const ran = command(turn.replace("shared-", "shared-show-"), "end");
      assert(ran.receipt > typed(turn).receipt && ran.receipt < look(turn).receipt, turn);
      assert.deepEqual([ran.dashpot.status, Number(ran.env.CLAUDE_PID), ran.env.CLAUDE_CODE_SESSION_ID, ran.cwd], [0, pid, sessionId, main], turn);
      assert.deepEqual(attachedAt(turn), terminals, turn);
      for (const name of terminals) assert(look(turn).clients[name].shows.includes(turn), `${turn} in ${name}`);
    }
  });
  check("a prompt from one client while the other's turn ran published its hook within 5 s, and that turn took it in", () => {
    const [start, end] = ["start", "end"].map((phase) => command("shared-long", phase));
    assert.equal(typed("shared-long").client, "a");
    assert(typed("shared-queued").receipt > start.receipt);
    const during = between(typed("shared-long"), look("shared-queued"));
    assert.deepEqual(during.map((record) => record.event), ["UserPromptSubmit", "UserPromptSubmit", "Stop"]);
    assert(during[1].receipt > typed("shared-queued").receipt && during[1].receipt < end.receipt);
    assert(during[1].receiptTime - typed("shared-queued").receiptTime < 5000);
    assert(command("shared-show-queued", "start").receipt > end.receipt && command("shared-show-queued", "end").receipt < during[2].receipt);
  });
  check("the session kept its id, process and directory throughout, whichever client was there", () => {
    const turn = ["UserPromptSubmit", "Stop"];
    assert.deepEqual(own.map((record) => record.event), ["SessionStart", ...turn, ...turn, ...turn, "UserPromptSubmit", ...turn, ...turn, ...turn, "SessionEnd"]);
    for (const record of own) {
      assert.deepEqual([Number(record.env.CLAUDE_PID), record.payload.cwd], [pid, main], record.event);
      assert(record.ancestry.some((entry) => entry.pid === pid), record.event);
    }
    for (const label of live) {
      const { agents, others } = records.find((record) => record.kind === "agents" && record.label === label);
      assert.deepEqual([agents.map((agent) => [agent.sessionId, agent.pid, agent.cwd]), others], [[[sessionId, pid, main]], []], label);
    }
  });
  check("Dashpot showed one Agent Run throughout, bound since the same moment", () => {
    const run = observation("alone").issueRuns;
    assert.deepEqual([Object.keys(run), run.I_fixture_1.length], [["I_fixture_1"], 1]);
    for (const label of live) {
      assert.deepEqual(observation(label).issueRuns, run, label);
      assert.deepEqual(observation(label).runs.filter((listed) => listed.issueId).map((listed) => [listed.issueId, listed.processOrSession, listed.observationTarget, listed.state, listed.orphaned]),
        [["I_fixture_1", `claude-code pid ${pid}`, main, "waiting", false]], label);
    }
  });
  check("no client published a hook while it was attached, nor when its terminal was killed or its session stopped", () => {
    for (const name of left) for (const record of fromClient(name)) assert(record.receipt > look(`${name}-left`).receipt, name);
    assert.deepEqual([...fromClient("b"), ...fromClient("c")], []);
    const kill = records.find((record) => record.kind === "action.kill" && record.client === "b");
    assert.deepEqual(between(kill, look("c-attached")), []);
    assert.deepEqual([attachedAt("b-gone"), look("b-gone").clients.b.process], [[], null]);
  });
  check("`/exit` in one of two clients left the other attached; in any client it turned the client's process into the `claude agents` view", () => {
    assert.deepEqual([attachedAt("only-left"), attachedAt("a-left")], [[], ["b"]]);
    for (const name of left) {
      const client = look(`${name}-left`).clients[name];
      assert.deepEqual([client.process.pid, client.process.cmdline], [client.pid, `$HOME/.local/share/claude/versions/${expectedVersion} agents`], name);
    }
  });
  check("the one extra session was that view's pre-warmed spare, the same after `/exit` in the only client as in one of two", () => {
    assert.deepEqual(Object.keys(look("only-closed").clients), ["only"]);
    assert.deepEqual(records.filter((record) => record.kind === "terminal" && record.receipt < look("only-closed").receipt).map((record) => record.label), ["client-only"]);
    // A start and two ends for each, checked below, and nothing else.
    assert.equal(hooks.length - own.length, 3 * left.length);
    for (const name of left) {
      const started = between(typed("/exit", name), look(`${name}-left`));
      assert.deepEqual(started.map((record) => [record.event, record.payload.source]), [["SessionStart", "startup"]], name);
      const [{ ancestry, payload: { session_id: spare } }] = started;
      const host = ancestry.find((entry) => entry.cmdline.startsWith("claude bg-spare --bg-spare "));
      assert(host && host.pid !== pid && !ancestry.some((entry) => entry.pid === look(`${name}-left`).clients[name].pid), name);
      const ended = between(look(`${name}-left`), look(`${name}-closed`));
      assert.deepEqual(ended.map((record) => [record.event, record.payload.reason]), [["SessionEnd", "other"], ["SessionEnd", "other"]], name);
      // The view's own process ends a session that never started.
      const [view, ...others] = fromClient(name);
      assert.deepEqual([view.event, others], ["SessionEnd", []], name);
      assert.equal(hooks.filter((record) => record.payload.session_id === view.payload.session_id).length, 1, name);
      assert(ended.some((record) => record.payload.session_id === spare && record.ancestry.some((entry) => entry.pid === host.pid)), name);
    }
  });
  check("Dashpot listed that session while the view was open, with no Agent Run, beside an unchanged row for the bound one", () => {
    const bound = (label) => observation(label).runs.filter((run) => run.issueId);
    const workRecords = (label) => observation(label).stateFiles[main].filter((file) => /^work\/[^.].*\.json$/.test(file));
    assert.equal(workRecords("alone").length, 1);
    for (const label of live) {
      const name = left.find((client) => label === `${client}-left`);
      const expected = name ? [[`${between(typed("/exit", name), look(label))[0].payload.session_id} hook`, "waiting", main]] : [];
      assert.deepEqual(observation(label).runs.filter((run) => !run.issueId).map((run) => [run.processOrSession, run.state, run.observationTarget]), expected, label);
      assert.deepEqual([bound(label), workRecords(label)], [bound("alone"), workRecords("alone")], label);
    }
  });
  check("`claude stop` let the last client go and ended the run once the settler's window was over", () => {
    assert.equal(own.at(-1).payload.reason, "other");
    assert.deepEqual([look("stopping").clients.c.process, look("stopping").clients.c.exited], [null, { status: 0, signal: null }]);
    assert.deepEqual(observation("stopping").runs.map((run) => [run.issueId, run.orphaned]), [["I_fixture_1", true]]);
    assert.deepEqual(observation("stopped").runs, []);
  });
  check("`CLAUDE_CODE_SESSION_ATTENDED` was 0 in every hook of the session, so it does not say that a client is attached", () => {
    assert.deepEqual([...new Set(own.map((record) => record.env.CLAUDE_CODE_SESSION_ATTENDED))], ["0"]);
  });
};

// The language-server run (#697): where a terminal session's language server
// works once the session has left the Worktree it started the server in, and
// whether the server outlives the session.
const verifyLanguageServer = (records) => {
  verifyEnvironment(records, "language server");
  const { hooks } = evidence(records);
  const sessions = ["exited", "closed"].map((name) => {
    const { host, session, by } = records.find((record) => record.kind === "language-server.ending" && record.name === name);
    const looks = Object.fromEntries(records.filter((record) => record.kind === "language-servers" && record.session === name).map((record) => [record.label, record]));
    const [server] = looks.write.servers;
    const log = records.findLast((record) => record.kind === "language-server.log").events.filter((event) => event.pid === server?.pid);
    const moved = (tool) => hooks.find((record) => record.payload.session_id === session && record.payload.tool_name === tool);
    return { name, host, session, by, looks, server, log, moved };
  });
  const blockers = (look, kind) => look.removal.obstacles.filter((obstacle) => obstacle.kind === kind);
  check("the first Write after EnterWorktree, not the move itself, started the server, in the Worktree entered", () => {
    for (const { name, host, looks, server, moved } of sessions) {
      assert.equal(moved("EnterWorktree").payload.cwd, sibling, name);
      assert.deepEqual(looks.enter.servers, [], name);
      assert.deepEqual([looks.write.servers.length, server.ppid, server.cwd], [1, host, sibling], name);
    }
  });
  check("ExitWorktree(keep) neither moved nor stopped it, and it also served a file written in the main Worktree", () => {
    for (const { name, looks, server, log, moved } of sessions) {
      const left = moved("ExitWorktree");
      assert.deepEqual([left.payload.cwd, left.toolInput.action], [main, "keep"], name);
      assert(left.receipt > looks.write.receipt && left.receipt < looks.leave.receipt, name);
      for (const label of ["leave", "main"]) assert.deepEqual(looks[label].servers, [server], `${name} ${label}`);
      assert.deepEqual(log.filter((event) => event.method === "textDocument/didOpen").map((event) => event.file), [`${name}-sibling.spikelang`, `${name}-main.spikelang`], name);
    }
  });
  check("meanwhile `dashpot worktree check` refused the Worktree for the server's process, naming the session it came from", () => {
    for (const { name, host, session, looks, server } of sessions) {
      for (const label of ["leave", "main"]) {
        assert.equal(looks[label].removal.removable, false);
        assert.deepEqual(blockers(looks[label], "agent-session"), [], name);
        const [{ detail }, ...rest] = blockers(looks[label], "process");
        assert.deepEqual(rest, [], name);
        assert(detail.startsWith(`A process is running inside this Worktree: pid ${server.pid} `), detail);
        assert(detail.includes(`started under the Host Process (pid ${host}) of Claude Code session ${session}.`), detail);
      }
    }
  });
  check("the server was gone 1 s after its session ended, by `/exit` or with its terminal, and no longer kept the Worktree", () => {
    assert.deepEqual(sessions.map((session) => session.by), ["/exit", "SIGKILL of its terminal"]);
    for (const { name, looks } of sessions) {
      assert(looks["after-1s"].sinceEndMs < 1500, `${name}: ${looks["after-1s"].sinceEndMs}`);
      for (const label of ["after-1s", "after-5s"]) {
        assert.deepEqual(looks[label].servers, [], `${name} ${label}`);
        assert.deepEqual(blockers(looks[label], "process"), [], `${name} ${label}`);
      }
    }
  });
  check("Claude Code itself ended the server: it asked for `shutdown`, then sent SIGTERM", () => {
    for (const { name, log } of sessions) assert.deepEqual(log.slice(-2).map((event) => event.method ?? event.by), ["shutdown", "SIGTERM"], name);
  });
};

const [trace, idleTrace] = process.argv.slice(2).filter((argument) => !isRelease(argument));
assert(trace, "Pass the acceptance trace, and optionally the idle-eviction trace, or the trace of another scenario");
const loaded = load(trace);
const { sessionEnds, backgroundLeadMinutes, attachClients, languageServer } = loaded.find((record) => record.kind === "environment");
if (sessionEnds) verifySessionEnds(loaded);
else if (backgroundLeadMinutes) verifyBackgroundLead(loaded);
else if (attachClients) verifyAttachClients(loaded);
else if (languageServer) verifyLanguageServer(loaded);
else verifyAcceptance(loaded);
if (idleTrace) verifyIdle(load(idleTrace));
for (const claim of checks) console.log(`ok - ${claim}`);
console.log(`${checks.length} claims verified`);
