// dashpot-managed-plugin: opencode
// The Dashpot observation plugin for OpenCode v2, written by `dashpot integrate
// opencode` and removed by `dashpot integrate opencode --remove`; an edit here
// is overwritten by the next integration.
//
// It is deliberately thin. It reports OpenCode's own session events and
// permission asks, in OpenCode's own order, and the turns already running when
// it loads and the moves and turn ends it finds it missed, to the installed
// Dashpot helper, one bounded subprocess per publication, and prepares every
// shell so that only OpenCode's own step for a model's shell can give it a
// session identity. It also asks the helper, once for each session a server
// takes up, whether the session's Agent Run was orphaned, and adds what the
// helper answers to the session for its model to read. Every decision about
// what a publication means is the helper's. A failed publication never fails an
// OpenCode tool or prompt.
//
// One server sets up one instance of this plugin per OpenCode location, and
// every instance receives every event of the whole server. The instances of
// one server share a registry on `globalThis`, which admits each event once,
// keeps each session's location and parent, and sends each session's
// publications to the helper one at a time (ADR 0090).
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";

const HELPER = "__DASHPOT_OPENCODE_HELPER__";
const PROTOCOL = 2;
// One helper invocation: Python start, Git and process probes, the write.
const PUBLICATION_DEADLINE_MS = 3000;
// A shell waits at most this long for the publications already admitted.
const SHELL_WAIT_MS = 3000;
const METADATA_DEADLINE_MS = 500;
// How long a session's own queue waits for what its root's queue held.
const ROOT_QUEUE_WAIT_MS = 10000;
// The admitted publications the last instance's cleanup lets finish first.
const CLEANUP_DRAIN_MS = 1000;
// How long a session's first prompt or tool call here waits to learn whether
// its Agent Run was orphaned.
const ORPHAN_WAIT_MS = 2000;
const QUEUE_LIMIT = 16;
const HELPER_LIMIT = 8;
const PARENT_DEPTH_LIMIT = 8;
// How long a listed session's `wait` has to answer that nothing runs it here,
// and how many of a location's most recently updated sessions catch-up reads.
const CATCH_UP_SETTLE_MS = 200;
const CATCH_UP_LIMIT = 200;
// How long a session whose times say its turn is over has to be let go by this
// process. No shell waits for it.
const LET_GO_MS = 3000;
// Bounds on what the registry remembers: event ids are admitted within
// moments of each other by every instance, and sessions are re-read on demand.
const SEEN_LIMIT = 4096;
const SESSION_LIMIT = 4096;
const ROUTED_LIMIT = 256;
const ASK_LIMIT = 1024;
const REGISTRY = Symbol.for("dashpot.opencode.registry.v2");
// The claims of a harness that launched OpenCode, which a command inside
// OpenCode must never inherit.
const CLAIM_VARIABLES = ["DASHPOT_AGENT_SESSION", "CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID"];
const PUBLISHED = new Set([
  "session.created",
  "session.forked",
  "session.execution.started",
  "session.execution.succeeded",
  "session.execution.failed",
  "session.execution.interrupted",
  "session.moved",
  "session.deleted",
  "permission.asked",
  "permission.replied",
]);
const REASON = /^[a-z][a-z0-9_-]{0,63}$/;
const SESSION = /^[A-Za-z0-9._:-]+$/;
const ASK = /^[A-Za-z0-9._:-]{1,128}$/;
// How `ctx.session.get` names a session OpenCode does not have: since 2.6.0 by
// the first, the public error, and before that by the second, its internal tag.
const NOT_FOUND = new Set(["SessionNotFoundError", "Session.NotFoundError"]);

const sleep = (milliseconds) => new Promise((resolve) => setTimeout(resolve, Math.max(0, milliseconds)));
const bounded = (map, limit) => {
  while (map.size > limit) map.delete(map.keys().next().value);
};
const directoryOf = (location) => (typeof location?.directory === "string" ? location.directory : null);

// The server-wide state every instance of this plugin shares. Each instance
// is its own module evaluation, so module state is never shared.
const registry = () => {
  // `sessions` holds each session's location and parent. A location that may
  // have changed while no instance listened is `doubted` until `settling`, its
  // one settlement, is over; a move heard before then is noted in `heardFrom`,
  // and a missed one that was published leaves the session `strayed`.
  const shared = (globalThis[REGISTRY] ??= {
    live: new Map(),
    seen: new Map(),
    sessions: new Map(),
    queues: new Map(),
    pending: new Set(),
    routed: new Set(),
    helpers: 0,
    waiters: [],
    barrier: Promise.resolve(),
  });
  // Each session's latest execution known here: when OpenCode says its last
  // event was created, whether that was its start (`running`), and whether
  // catch-up found that start rather than an event. An end no instance received
  // has `told`, which resolves to what the helper made of it.
  // Set apart, because a reload after an upgrade keeps the older registry. An
  // entry of a plugin from before `running` names no turn as running.
  shared.turns ??= new Map();
  // Each permission ask published and not known to be over, by its id: the
  // session that asks and the location whose asks it is one of.
  shared.asks ??= new Map();
  // The question whether a session's run is orphaned, by the session it was
  // asked about; null for a session seen to begin here, which needs none.
  shared.orphanQuestions ??= new Map();
  // When this server's process started, by the clock that dates its sessions.
  shared.startedAt ??= Date.now() - process.uptime() * 1000;
  return shared;
};

// Run the helper once, killing it at its deadline; resolve its
// acknowledgment, or null for anything else.
const invoke = async (shared, generation, request) => {
  const deadline = Date.now() + PUBLICATION_DEADLINE_MS;
  while (shared.helpers >= HELPER_LIMIT) {
    if (Date.now() >= deadline) return null;
    await new Promise((resolve) => {
      // A waiter that times out leaves the queue, so a released slot always
      // wakes one that still waits.
      const timer = setTimeout(() => {
        const index = shared.waiters.indexOf(wake);
        if (index >= 0) shared.waiters.splice(index, 1);
        resolve();
      }, deadline - Date.now());
      const wake = () => {
        clearTimeout(timer);
        resolve();
      };
      shared.waiters.push(wake);
    });
  }
  shared.helpers++;
  // A helper killed at its deadline holds its slot until it exits, so a
  // stalled helper holds back further helpers rather than piling them up.
  let released = false;
  const release = () => {
    if (released) return;
    released = true;
    shared.helpers--;
    shared.waiters.shift()?.();
  };
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(HELPER, [], { stdio: ["pipe", "pipe", "ignore"] });
    } catch {
      release();
      resolve(null);
      return;
    }
    let output = "";
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(value);
    };
    const timer = setTimeout(() => {
      try {
        child.kill("SIGKILL");
      } catch {}
      finish(null);
    }, Math.max(1, deadline - Date.now()));
    child.on("error", () => {
      release();
      finish(null);
    });
    child.on("close", () => {
      release();
      let acknowledgment = null;
      try {
        acknowledgment = JSON.parse(output.trim().split("\n").pop());
      } catch {}
      finish(acknowledgment);
    });
    child.stdout.on("data", (chunk) => {
      output += chunk;
    });
    child.stdin.on("error", () => {});
    child.stdin.end(
      JSON.stringify({
        ...request,
        protocol: PROTOCOL,
        generation,
        pid: process.pid,
        deadlineMs: Math.max(1, deadline - Date.now()),
      }),
    );
  });
};

// Whether no earlier process can have run a session: it was created after this
// server started, and has no execution recorded. Another server with the same
// database may have created it and run it since, and a clock set back may date
// an older session so; but then OpenCode has recorded an execution of it.
const beganHere = (shared, { time } = {}) =>
  typeof time?.created === "number" && time.created >= shared.startedAt && time.busy == null && time.idle == null;

// Read one session from OpenCode through any live instance, bounded: its
// location and parent, `{missing: true}` only when OpenCode answers that it
// has no such session, and null for anything else.
const read = async (shared, sessionID, milliseconds) => {
  const ctx = [...shared.live.values()].pop();
  if (!ctx || milliseconds <= 0) return null;
  try {
    const answer = await Promise.race([ctx.session.get({ sessionID }), sleep(milliseconds).then(() => null)]);
    // The session itself, or wrapped as `data` like a v1 SDK answer.
    const info = answer?.data ?? answer ?? null;
    if (info?.id !== sessionID) return null;
    const location = directoryOf(info.location);
    if (!location) return null;
    return { location, parentID: info.parentID ?? null, reverting: Boolean(info.revert), fresh: beganHere(shared, info) };
  } catch (error) {
    return NOT_FOUND.has(error?._tag) || NOT_FOUND.has(error?.name) ? { missing: true } : null;
  }
};

const remember = (shared, sessionID, location, parentID) => {
  const known = { location, parentID: parentID ?? null };
  shared.sessions.delete(sessionID);
  shared.sessions.set(sessionID, known);
  bounded(shared.sessions, SESSION_LIMIT);
  return known;
};

// The root a session's activity belongs to, from what the registry knows
// now; null when any link is unknown. `known` is what it holds of the root,
// and `location` where the root is, null while that is doubted.
const routeKnown = (shared, sessionID) => {
  let current = sessionID;
  let known = shared.sessions.get(current);
  for (let depth = 0; known?.parentID && depth < PARENT_DEPTH_LIMIT; depth++) {
    current = known.parentID;
    known = shared.sessions.get(current);
  }
  return known && !known.parentID ? { root: current, known, location: known.doubted ? null : known.location } : null;
};

// Keep `tellOrphaned` from asking about a session again.
const noteQuestion = (shared, sessionID, question) => {
  shared.orphanQuestions.set(sessionID, question);
  bounded(shared.orphanQuestions, SESSION_LIMIT);
};

// Publish a root's move that no live instance received, so that nothing
// leaves the session where it was as well (ADR 0244). It is published again if
// the helper did not acknowledge it, since no later event would say it.
const publishMissedMove = async (shared, generation, root, from, to) => {
  routed(shared, from);
  routed(shared, to);
  const publication = { kind: "moved", session: { id: root, root, location: from }, to };
  return (await invoke(shared, generation, publication)) ?? invoke(shared, generation, publication);
};

// Where a root was for what was admitted while `known` was held of it. One
// that may have moved while no instance listened is read again, and its move
// published if it has. Every publication admitted in that doubt awaits this
// one settlement, whichever queue it is in, so none overtakes the move. A
// move heard since says where the root was until then, which OpenCode no
// longer does. Where nothing says, as for a session OpenCode has deleted, the
// root stays where it was last known, in doubt, and the next publication asks
// again.
const settleRoot = (shared, generation, root, known) => {
  if (!known.doubted) return known.location;
  const settle = async () => {
    const answer = await (known.heardFrom ? null : read(shared, root, METADATA_DEADLINE_MS));
    const location = known.heardFrom ?? answer?.location;
    if (location && location !== known.location) {
      await publishMissedMove(shared, generation, root, known.location, location);
      known.location = location;
      known.strayed = true;
    }
    // Unless no instance was live again meanwhile, which doubts it anew.
    if (known.settling === settling) {
      known.settling = null;
      known.doubted = !location;
    }
    return known.location;
  };
  const settling = (known.settling ??= settle());
  return settling;
};

// The same route, reading unknown sessions and doubted roots from OpenCode:
// unknown parentage is never read as a root. The first publication of a
// session's own queue waits for what its root's queue held when the session's
// parent was learned, since a move may be among it. From then on the session's
// events join that queue and wait for this one, so a later look at it could
// wait for itself. A recovered deletion of the session may have joined it even
// before, so the wait is bounded.
const route = async (shared, generation, sessionID) => {
  let current = sessionID;
  let ahead;
  for (let depth = 0; depth <= PARENT_DEPTH_LIMIT; depth++) {
    let known = shared.sessions.get(current);
    if (!known) {
      const answer = await read(shared, current, METADATA_DEADLINE_MS);
      if (!answer?.location) return null;
      known = shared.sessions.get(current);
      if (!known) {
        const { parentID } = answer;
        if (parentID) ahead = shared.queues.get(routeKnown(shared, parentID)?.root ?? parentID)?.tail;
        known = remember(shared, current, answer.location, parentID);
      }
    }
    if (!known.parentID) {
      if (ahead) await Promise.race([ahead, sleep(ROOT_QUEUE_WAIT_MS)]);
      return { root: current, location: await settleRoot(shared, generation, current, known) };
    }
    current = known.parentID;
  }
  return null;
};

// Where to publish what was admitted with this route: a later move never
// redirects it, and a doubted root is settled first.
const placed = async (shared, generation, sessionID, admitted) => {
  if (!admitted) return route(shared, generation, sessionID);
  const { root, known } = admitted;
  return { root, location: admitted.location ?? (await settleRoot(shared, generation, root, known)) };
};

// One ordered queue per root: a root's publications and its children's reach
// the helper one at a time, in the order they were admitted, so a child's
// event never overtakes its root's move; separate roots publish
// concurrently. A child whose root was not known yet has a queue of its own,
// which its later publications in its root's wait for. Every publication
// first waits for a last instance's cleanup to finish marking its sessions.
const enqueue = (shared, key, sessionID, task, { always = false } = {}) => {
  let queue = shared.queues.get(key);
  if (!queue) {
    queue = { tail: Promise.resolve(), pending: 0 };
    shared.queues.set(key, queue);
  }
  // A full queue loses the event; the session's next accepted publication
  // corrects its state. None would correct a lost answer to a permission ask,
  // or a Sub-agent's lost end, so an answer and a missed end are always taken,
  // and take no other event's place. The asks and the turns kept bound them.
  if (!always && queue.pending >= QUEUE_LIMIT) return undefined;
  if (!always) queue.pending++;
  const apart = key === sessionID ? undefined : shared.queues.get(sessionID)?.tail;
  const run = queue.tail
    .then(() => apart)
    .then(() => shared.barrier)
    .then(task)
    .catch(() => null)
    .finally(() => {
      if (!always) queue.pending--;
      shared.pending.delete(run);
      if (queue.tail === run && shared.queues.get(key) === queue) shared.queues.delete(key);
    });
  queue.tail = run;
  shared.pending.add(run);
  return run;
};

const routed = (shared, location) => {
  shared.routed.delete(location);
  shared.routed.add(location);
  while (shared.routed.size > ROUTED_LIMIT) shared.routed.delete(shared.routed.values().next().value);
};

// Keep when a session's latest execution last changed, and how.
const learn = (shared, sessionID, at, { running, caughtUp = false }) => {
  if (typeof at !== "number") return;
  shared.turns.delete(sessionID);
  shared.turns.set(sessionID, { at, running, caughtUp });
  bounded(shared.turns, SESSION_LIMIT);
};

// Publish that a session's ask opened or is over. OpenCode numbers neither
// event, so the queue's order alone places them among the session's others.
// An answer the helper did not acknowledge is published once more, since
// until the asker's next boundary nothing else would end the ask.
const publishAsk = (shared, generation, sessionID, type, request, id) => {
  const admitted = routeKnown(shared, sessionID);
  const answer = type === "permission.replied";
  const publish = async () => {
    const found = await placed(shared, generation, sessionID, admitted);
    if (!found) return null;
    routed(shared, found.location);
    const publication = {
      kind: "event",
      session: { id: sessionID, root: found.root, location: found.location },
      event: { id, type, request },
    };
    const acknowledgment = await invoke(shared, generation, publication);
    return acknowledgment || !answer ? acknowledgment : invoke(shared, generation, publication);
  };
  return enqueue(shared, admitted?.root ?? sessionID, sessionID, publish, { always: answer });
};

// Admit a permission ask or its answer. An ask with no `source` was made by
// no tool call, so no turn waits on it and no turn's end would end it: it is
// left out, and so is the answer to any ask that was.
const admitAsk = (shared, generation, event) => {
  const { sessionID, id, requestID, source } = event.data ?? {};
  const asked = event.type === "permission.asked";
  const request = asked ? id : requestID;
  if (typeof sessionID !== "string" || !SESSION.test(sessionID)) return;
  if (typeof request !== "string" || !ASK.test(request)) return;
  if (asked) {
    if (!source) return;
    const location = directoryOf(event.location) ?? shared.sessions.get(sessionID)?.location ?? null;
    shared.asks.set(request, { sessionID, location });
    bounded(shared.asks, ASK_LIMIT);
  } else if (!shared.asks.delete(request)) return;
  publishAsk(shared, generation, sessionID, event.type, request, event.id);
};

// Admit one event: place its session from what the event says, and queue its
// publication with the route the registry knows at admission, so a later
// move never redirects an earlier event. A session the registry cannot yet
// route, or whose root's location is doubted, is read from OpenCode when its
// turn comes, and routed to where its root is then.
const admit = (shared, generation, event) => {
  if (event.type.startsWith("permission.")) return admitAsk(shared, generation, event);
  const data = event.data ?? {};
  const sessionID = data.sessionID;
  const sequence = event.durable?.seq;
  if (typeof sessionID !== "string" || !SESSION.test(sessionID) || !Number.isInteger(sequence)) return;
  let told = null;
  if (event.type.startsWith("session.execution.")) {
    const turn = shared.turns.get(sessionID);
    const running = event.type === "session.execution.started";
    // The start catch-up has published already.
    if (running && turn?.caughtUp && turn.at === event.created) return;
    // The end a load has published already, if the helper writes it. OpenCode
    // may record an end as later than its event, never as earlier.
    if (!running && event.created <= turn?.at) told = turn.told;
    learn(shared, sessionID, event.created, { running });
  }
  if (event.type.startsWith("session.execution.") || event.type === "session.deleted") {
    // An execution's boundary ends its session's asks, and an interruption
    // publishes no answer to them (ADR 0219). The helper does the same.
    for (const [request, ask] of shared.asks) if (ask.sessionID === sessionID) shared.asks.delete(request);
  }
  let from = null;
  let to = null;
  let doubted = null;
  // No earlier process ran a session that begins here.
  if (event.type === "session.created" || event.type === "session.forked") noteQuestion(shared, sessionID, null);
  if (event.type === "session.created") {
    const location = directoryOf(event.location) ?? directoryOf(data.location);
    if (location) remember(shared, sessionID, location, data.parentID);
  } else if (event.type === "session.forked") {
    // A fork's `parentID` is its source, never its parent: a fork is a root.
    const location = directoryOf(event.location);
    if (location) remember(shared, sessionID, location, null);
  } else if (event.type === "session.moved") {
    to = directoryOf(data.location);
    if (!to) return;
    const known = shared.sessions.get(sessionID);
    from = directoryOf(event.location) ?? known?.location ?? null;
    // What was admitted before this move belongs where a doubted root left
    // from. If that is not where it was last known, a move was missed.
    if (known?.doubted && !known.parentID) {
      doubted = known;
      doubted.heardFrom = from;
    }
    if (known) remember(shared, sessionID, to, known.parentID);
  }
  const admitted = routeKnown(shared, sessionID);
  const reason = typeof data.reason === "string" && REASON.test(data.reason) ? data.reason : undefined;
  enqueue(shared, admitted?.root ?? sessionID, sessionID, async () => {
    if ((await told) === "accepted") return null;
    const found = await placed(shared, generation, sessionID, admitted);
    if (!found) return null;
    const moved = event.type === "session.moved";
    if (moved && !from) return null;
    if (doubted) await settleRoot(shared, generation, sessionID, doubted);
    // A move routes by where its session was; a child's events by its root.
    const location = moved && found.root === sessionID ? from : found.location;
    routed(shared, location);
    if (moved) routed(shared, to);
    const acknowledgment = await invoke(shared, generation, {
      kind: "event",
      session: { id: sessionID, root: found.root, location },
      event: { id: event.id, type: event.type, sequence, reason, to: moved ? to : undefined },
    });
    if (event.type === "session.deleted") shared.sessions.delete(sessionID);
    return acknowledgment;
  });
};

// Publish a deletion no live instance received: the helper returned the
// roots hosted here or listing Sub-agents hosted here, with only this
// server's Sub-agents. A timeout or an error is never read as a deletion.
const recover = async (shared, generation, location, sessions) => {
  for (const recovered of sessions ?? []) {
    if (typeof recovered?.id !== "string") continue;
    // A root's deletion makes the helper refuse later publications for
    // that root. Recover its missing children before that boundary.
    const ids = [...(Array.isArray(recovered.subagents) ? recovered.subagents : []), recovered.id];
    for (const id of ids) {
      if (typeof id !== "string") continue;
      const answer = await read(shared, id, METADATA_DEADLINE_MS);
      if (!answer?.missing) continue;
      enqueue(shared, recovered.id, id, () =>
        invoke(shared, generation, { kind: "gone", session: { id, root: recovered.id, location } }),
      );
    }
  }
};

// When a session's execution began, if OpenCode records none of its ends
// since: `time.busy` and `time.idle` are its latest start and end. A release
// that records no `busy`, such as 2.0.22, has nothing to catch up.
const busySince = (info) => {
  const { busy, idle } = info?.time ?? {};
  return typeof busy === "number" && busy > (idle ?? -1) ? busy : null;
};

// Whether this process is running the execution that began at `busy`, in a
// session still at `location`.
const runningHere = async (ctx, sessionID, busy, location) => {
  const waiting = new AbortController();
  let running = true;
  const settle = () => {
    running = false;
  };
  try {
    ctx.session.wait({ sessionID }, { signal: waiting.signal }).then(settle, settle);
    await sleep(CATCH_UP_SETTLE_MS);
    const answer = await ctx.session.get({ sessionID });
    const now = answer?.data ?? answer;
    return running && busySince(now) === busy && directoryOf(now.location) === location;
  } finally {
    waiting.abort();
  }
};

// Publish the turn of each root session that was already running here when
// this instance loaded: a restarted server resumes the turns its stop cut
// off before it loads any plugin, so no instance receives their starts
// (ADR 0218). The recorded times are shared by every server on the same
// data, so they only name candidates: `wait`, which answers at once for a
// session this process is not running and never starts one, must still be
// pending when the times are read again. An execution event that arrived
// meanwhile settles the session itself. A start already known is caught up
// only for a session that moved here while no instance listened, behind that
// move (ADR 0244).
const catchUp = async (shared, ctx, generation, location) => {
  const answer = await ctx.session.list({ directory: location, limit: CATCH_UP_LIMIT });
  const listed = answer?.data ?? answer;
  if (!Array.isArray(listed)) return;
  const catchUpOne = async (info) => {
    const id = info?.id;
    const busy = busySince(info);
    if (busy === null || info.parentID || typeof id !== "string" || !SESSION.test(id)) return;
    const before = shared.turns.get(id);
    const last = shared.sessions.get(id);
    const strayed = last?.doubted ? last.location !== location : last?.strayed;
    const learned = () => (shared.turns.get(id)?.at ?? -1) >= busy;
    if ((learned() && !strayed) || !(await runningHere(ctx, id, busy, location))) return;
    if ((learned() && shared.turns.get(id) !== before) || !shared.live.has(generation)) return;
    // A move that arrived meanwhile took it from here. The registry holds no
    // location for a session it has not placed yet, only the move's queue.
    const known = shared.sessions.get(id);
    if (known ? !known.doubted && known.location !== location : shared.queues.has(id)) return;
    // Nothing yields between those checks and the queue, so an end is admitted
    // either before them or behind this publication.
    learn(shared, id, busy, { running: true, caughtUp: true });
    await enqueue(shared, id, id, async () => {
      if (known?.doubted && (await settleRoot(shared, generation, id, known)) !== location) return null;
      routed(shared, location);
      return invoke(shared, generation, { kind: "busy", session: { id, root: id, location } });
    });
  };
  await Promise.all(listed.map((info) => catchUpOne(info).catch(() => {})));
};

// When a session's latest execution ended, if it began at `since` or later and
// OpenCode records its end.
const idleSince = (info, since) => {
  const { busy, idle } = info?.time ?? {};
  if (typeof busy !== "number" || typeof idle !== "number") return null;
  return busy >= since && idle >= busy ? idle : null;
};

// Publish the end of each turn whose start is known here and whose end no
// instance received, as when it fell between a reload's last cleanup and its
// first setup (ADR 0251). A turn wrongly published as ended would let Cleanup
// remove a Worktree in use, so the recorded times only name candidates, as in
// `catchUp`: they are shared by every server on the same data, and a turn that
// starts within the millisecond its session's last one ended reads as over. So
// `wait` must have answered too, which it does once this process runs nothing
// for the session, and the times read after it must still say so. An execution
// event that arrives meanwhile settles the session itself.
const endMissed = async (shared, ctx, generation) => {
  const endOne = async ([id, turn]) => {
    const ended = async () => {
      const answer = await ctx.session.get({ sessionID: id });
      return idleSince(answer?.data ?? answer, turn.at);
    };
    if ((await ended()) === null) return;
    const waiting = new AbortController();
    try {
      const letGo = ctx.session.wait({ sessionID: id }, { signal: waiting.signal }).then(() => true);
      if (!(await Promise.race([letGo, sleep(LET_GO_MS)]))) return;
    } finally {
      waiting.abort();
    }
    const at = await ended();
    if (at === null || shared.turns.get(id) !== turn || shared.live.size === 0) return;
    // Nothing yields between those checks and the queue, so a later start is
    // admitted behind this publication. It goes where the session was last
    // known, in doubt or not, because its record is there: this says nothing of
    // where the session is now.
    const admitted = routeKnown(shared, id);
    const publish = async () => {
      const found = admitted
        ? { root: admitted.root, location: admitted.known.location }
        : await route(shared, generation, id);
      if (!found) return null;
      routed(shared, found.location);
      const publication = { kind: "ended", session: { id, root: found.root, location: found.location } };
      const acknowledgment = await invoke(shared, generation, publication);
      const result = (acknowledgment ?? (await invoke(shared, generation, publication)))?.result;
      return result === "rejected" ? null : (result ?? null);
    };
    const missed = { at, running: false, caughtUp: false };
    shared.turns.set(id, missed);
    missed.told = enqueue(shared, admitted?.root ?? id, id, publish, { always: true });
    // An end the helper did not acknowledge, or rejected as when it could not
    // tell which server called it, is left for the next load to find.
    if ((await missed.told) === null && shared.turns.get(id) === missed) shared.turns.set(id, turn);
  };
  const known = [...shared.turns].filter(([, turn]) => turn.running);
  await Promise.all(known.map((entry) => endOne(entry).catch(() => {})));
};

// Publish what became of the asks this instance's location had open when its
// earlier instance went. A location that shuts down, as every one does on
// `opencode reload`, cancels its asks, and may do so once no instance is left
// to hear it; `ctx.permission.list` gives those still open here (ADR 0219).
// Where OpenCode does not say, the ask is taken to be cancelled, as every one
// a reload finds is.
const settleAsks = async (shared, ctx, generation, location) => {
  const openOf = async (sessionID) => {
    try {
      const answer = await Promise.race([ctx.permission.list({ sessionID }), sleep(METADATA_DEADLINE_MS)]);
      const open = answer?.data ?? answer;
      return Array.isArray(open) ? open : [];
    } catch {
      return [];
    }
  };
  const settleOne = async ([request, { sessionID }]) => {
    const open = await openOf(sessionID);
    // Its own answer, or its session's boundary, may have arrived meanwhile.
    if (!shared.asks.has(request) || !shared.live.has(generation)) return;
    const still = open.some((ask) => ask?.id === request);
    if (!still) shared.asks.delete(request);
    const type = still ? "permission.asked" : "permission.replied";
    await publishAsk(shared, generation, sessionID, type, request, randomUUID());
  };
  const asked = [...shared.asks].filter(([, ask]) => ask.location === location);
  await Promise.all(asked.map(settleOne));
};

// Tell a session that another server ran that its Agent Run is orphaned, where
// the helper says so (ADR 0265). OpenCode awaits both hooks that call this: a
// prompt's before it admits the prompt, and a finished tool call's before the
// next model request. A turn that a restarted server resumed reaches only the
// second. So the message is in the next request, and adding it starts none.
// Each session is asked about once in this server, whatever comes of it, and
// a failure leaves the session as it was. A hook that runs meanwhile waits for
// the same question. An answer that comes too late is dropped: the session may
// have taken its work up again by then.
const tellOrphaned = (shared, ctx, generation, sessionID) => {
  if (typeof ctx.session.synthetic !== "function") return null;
  if (typeof sessionID !== "string" || !SESSION.test(sessionID)) return null;
  if (shared.orphanQuestions.has(sessionID)) return shared.orphanQuestions.get(sessionID);
  let waiting = true;
  const tell = async () => {
    const info = await read(shared, sessionID, METADATA_DEADLINE_MS);
    if (info?.reverting) {
      // OpenCode commits the undo once this hook is done, and would delete the
      // message with what it undoes. A later prompt or tool call asks.
      shared.orphanQuestions.delete(sessionID);
      return;
    }
    // A child session is a Sub-agent, which holds no run of its own.
    if (!info?.location || info.parentID || info.fresh || !waiting) return;
    const session = { id: sessionID, root: sessionID, location: info.location };
    const text = (await invoke(shared, generation, { kind: "orphaned", session }))?.context;
    if (!waiting || typeof text !== "string" || !text) return;
    await ctx.session.synthetic({ sessionID, text, description: "Dashpot: Agent Run orphaned", resume: false });
  };
  const question = Promise.race([tell().catch(() => {}), sleep(ORPHAN_WAIT_MS)]).then(() => {
    waiting = false;
  });
  noteQuestion(shared, sessionID, question);
  return question;
};

// A queued prompt asks nothing: OpenCode takes it alone, after all else that
// waits, so the message would get a model request of its own before it. But it
// is the last moment to see that a session began here, before its first turn.
const settleFresh = async (shared, sessionID) => {
  if (typeof sessionID !== "string" || !SESSION.test(sessionID) || shared.orphanQuestions.has(sessionID)) return;
  const info = await read(shared, sessionID, METADATA_DEADLINE_MS);
  if (info?.fresh && !shared.orphanQuestions.has(sessionID)) noteQuestion(shared, sessionID, null);
};

const majorVersion = (version) => Number.parseInt(String(version ?? "").split(".")[0], 10);

// Why a shell OpenCode v1 prepared cannot opt in: Dashpot observes v2 only.
const V1_REFUSAL = "opencode-v1";

export default {
  id: "dashpot.observation",
  // OpenCode 1.x loads this entry: it publishes nothing, and tells each
  // shell its `shell.env` hook prepares that Dashpot refuses OpenCode v1, so
  // `work start` says so (ADR 0090). A v2 claim inherited from an enclosing
  // OpenCode v2 shell is no claim here.
  server: async () => ({
    "shell.env": async (_input, output) => {
      const env = output?.env;
      if (!env) return;
      for (const name of CLAIM_VARIABLES) env[name] = "";
      env.DASHPOT_OPENCODE_PID = "";
      env.DASHPOT_OPENCODE_REFUSAL = V1_REFUSAL;
    },
  }),
  async setup(ctx) {
    // OpenCode 1.x calls `setup` too, with no `ctx.app`: this entry observes
    // OpenCode v2 only, and on any other release does nothing at all.
    if (majorVersion(ctx?.app?.version) !== 2) return async () => {};
    const shared = registry();
    // One instance is one Publisher Generation.
    const generation = randomUUID();
    // Until now no instance was live, so any session may have moved unheard,
    // however far the last one's cleanup got. Its parent never changes, and
    // goes on ordering its publications behind its root's (ADR 0244).
    if (shared.live.size === 0) {
      for (const known of shared.sessions.values()) Object.assign(known, { doubted: true, settling: null });
    }
    shared.live.set(generation, ctx);
    const location = directoryOf(ctx.location);

    if (location) {
      invoke(shared, generation, { kind: "register", location })
        .then((acknowledgment) =>
          acknowledgment?.result === "accepted" ? recover(shared, generation, location, acknowledgment.sessions) : null,
        )
        .catch(() => {});
    }

    const controller = new AbortController();
    (async () => {
      try {
        for await (const event of ctx.event.subscribe({ signal: controller.signal })) {
          if (!PUBLISHED.has(event?.type) || typeof event.id !== "string") continue;
          // Every instance receives every event; whichever does first admits it.
          if (shared.seen.has(event.id)) continue;
          shared.seen.set(event.id, generation);
          bounded(shared.seen, SEEN_LIMIT);
          admit(shared, generation, event);
        }
      } catch {}
    })();

    // Asked after the subscription above began, like the catch-up below, and for
    // every location: a turn may have ended where no instance is set up again.
    endMissed(shared, ctx, generation).catch(() => {});

    if (location) {
      // Asked after the subscription above began, so an end the times read
      // here do not show yet arrives as an event. A shell waits for this too,
      // so a resumed turn's first command finds its session running here.
      // The asks come after the turns, since a turn's start ends the asks
      // published before it.
      const caughtUp = catchUp(shared, ctx, generation, location)
        .catch(() => {})
        .then(() => settleAsks(shared, ctx, generation, location))
        .catch(() => {});
      const catching = Promise.race([caughtUp, sleep(SHELL_WAIT_MS)])
        .finally(() => shared.pending.delete(catching));
      shared.pending.add(catching);
    }

    await ctx.shell.hook("create.before", async (invocation) => {
      const env = invocation?.env;
      if (!env) return;
      // OpenCode sets both again after every plugin hook, for a model's shell
      // only, so with the pid below they are a claim no other shell can carry.
      delete env.OPENCODE_SESSION_ID;
      delete env.OPENCODE;
      // A refusal inherited from an enclosing OpenCode v1 shell is not this one's.
      delete env.DASHPOT_OPENCODE_REFUSAL;
      for (const name of CLAIM_VARIABLES) env[name] = "";
      env.DASHPOT_OPENCODE_PID = String(process.pid);
      // A session's first command finds the session's record.
      await Promise.race([Promise.allSettled([...shared.pending]), sleep(SHELL_WAIT_MS)]);
    });

    // A release without one of these hooks tells nothing there.
    const telling = async (event) => {
      try {
        await tellOrphaned(shared, ctx, generation, event?.sessionID);
      } catch {}
    };
    try {
      await ctx.session.hook("prompt", async (event) => {
        if (event?.delivery === "queue") await settleFresh(shared, event.sessionID).catch(() => {});
        else await telling(event);
      });
    } catch {}
    try {
      await ctx.tool.hook("execute.after", telling);
    } catch {}

    return async () => {
      controller.abort();
      shared.live.delete(generation);
      if (shared.live.size > 0) return;
      // The server's last live instance: let what it admitted finish briefly,
      // then mark the running sessions it published as observed by nothing,
      // unless an instance was set up meanwhile.
      await Promise.race([Promise.allSettled([...shared.pending]), sleep(CLEANUP_DRAIN_MS)]);
      if (shared.live.size > 0 || shared.routed.size === 0) return;
      // The marked sessions read unknown, so the next instance catches up on
      // those still running, though their starts were received.
      shared.turns.clear();
      const marking = invoke(shared, generation, { kind: "unobserved", locations: [...shared.routed] }).catch(() => null);
      shared.barrier = marking.then(() => {});
      await shared.barrier;
    };
  },
};
