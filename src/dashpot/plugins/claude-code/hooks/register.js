// dashpot-managed-mod: claude-code
//
// Tells Dashpot two things about this Claude Code session that no hook says.
//
// When a permission prompt opens, and when none is open any more (ADR 0223).
// `session.state` says that the session waits, not which prompt or whose, so
// the session has one ask at most here.
//
// When a turn goes on past its `Stop`, as a goal that is not met makes it, and
// when such a turn is cut short (ADR 0226).
//
// It observes and changes nothing: every event is passed on, and a helper that
// fails is not reported. An ask is told again at the next change.

const HELPER = "__DASHPOT_CLAUDE_CODE_HELPER__";
const HELPER_DEADLINE_MS = 10_000;
// A prompt that a person's own hook answers is open for some tens of
// milliseconds. One that is over within this time is nobody's to answer, and
// costs no helper run.
const SETTLE_MS = 1_000;

// Whether Dashpot was last told of an open prompt. `undefined` after a helper
// failed, which may or may not have written it.
let told = false;
// The main loop's turn whose latest step asked for no tool: its `Stop` hooks
// run now, and a further step means that the turn goes on.
let rested;
// The turn last reported as going on, and the report, which may still be running.
let continued;

const isAsking = (state) => state?.status === "waiting" && state.waitingFor === "permission prompt";

async function publish($, event) {
  const stdin = JSON.stringify({ ...event, session_id: await $.session.id(), cwd: await $.session.cwd() });
  const { exitCode } = await $.process.run([HELPER], { stdin, timeoutMs: HELPER_DEADLINE_MS });
  return exitCode === 0;
}

async function tell($, asking) {
  told = undefined;
  const event = { hook_event_name: asking ? "PermissionAsked" : "PermissionReplied", ask_id: "session" };
  if (await publish($, event)) told = asking;
}

// Never rejects: a step or an end waits for it, and must not fail with it.
async function tellOfTurn($, name, turnId) {
  try {
    await publish($, { hook_event_name: name, turn_id: turnId });
  } catch {
    // The session then reads as waiting until its next prompt.
  }
}

export function register(on) {
  on("session.state", async ($, e, next) => {
    const passed = await next(e);
    try {
      if (isAsking(e) && told !== true) {
        await $.clock.sleep(SETTLE_MS);
        if (isAsking((await $.session.info()).state)) await tell($, true);
      } else if (!isAsking(e) && told !== false) await tell($, false);
    } catch {
      // The next change of state tries again.
    }
    return passed;
  });

  on("turn.step", async function* ($, e, next) {
    // A subagent's loop is not the session's turn.
    if (e.agentId) return yield* next(e);
    const goesOn = rested === e.turnId;
    rested = undefined;
    // Told beside the model's request, so it costs the turn no time, and waited
    // for before the step ends, so the turn's next `Stop` comes after it.
    if (goesOn) continued = { turnId: e.turnId, report: tellOfTurn($, "TurnContinued", e.turnId) };
    const step = yield* next(e);
    if (goesOn) await continued.report;
    if (!step?.toolUses?.length) rested = e.turnId;
    return step;
  });

  on("turn.complete", async ($, e, next) => {
    const passed = await next(e);
    // An interrupt does not wait for the step's report, which could then be
    // stored after the turn's `Interrupt` with nothing to end what it began.
    if (e.reason !== "answer" && e.turnId === continued?.turnId) {
      await continued.report;
      await tellOfTurn($, "TurnCutShort", e.turnId);
    }
    return passed;
  });
}
