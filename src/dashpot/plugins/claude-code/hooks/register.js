// dashpot-managed-mod: claude-code
//
// Tells Dashpot two things about this Claude Code session that no hook says.
//
// When a permission prompt opens, and when none is open any more (ADR 0223).
// `session.state` says that the session waits, not which prompt or whose, so
// the session has one ask at most here.
//
// When the session's own turn is at work and no prompt's hook announced it, and
// when such a turn is cut short. Such a turn is one that goes on past its
// `Stop`, as while a goal is not met, or one that a queued prompt starts, whose
// hook ran when it was queued (ADR 0226, ADR 0231).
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
// Whether a prompt's hook, or a report, has said that a turn is at work. The
// hooks that end a turn undo it, and a step after that is of a turn nothing
// announced. It is taken as said until the first end this module hears.
let announced = true;
// What still says that a turn was cut short: its hooks, which the next turn does
// not wait for, and the report of its end.
let ending;
// The step last to find its turn unannounced, and its report once that began.
let unannounced;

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

// A report stored before the end of the turn before would be ended by it, so it
// follows what says so. One held up past the step is not made, since the turn's
// `Stop` could then come first: the next step tries again.
async function reportWork($, step) {
  await ending;
  if (step.isOver) return;
  announced = true;
  step.report = tellOfTurn($, "TurnContinued", step.turnId);
}

// What the settings' hooks say of the session's own turn: the prompt that
// begins one, and the three events that end one.
async function heardByHooks($, e, next) {
  // A subagent's prompt or end is not the session's.
  if (e.agent_id) return next(e);
  if (next.event === "classic.UserPromptSubmit") {
    announced = true;
    return next(e);
  }
  if (next.event === "classic.Stop") {
    // The turn waits for these hooks. A prompt queued while they run may be
    // stored on either side of the `Stop`, so its turn is reported.
    try {
      return await next(e);
    } finally {
      announced = false;
    }
  }
  if (next.event === "classic.Interrupt" || next.event === "classic.StopFailure") {
    // The next turn may begin while these run.
    announced = false;
    const ran = next(e);
    ending = Promise.allSettled([ending, ran]).then(() => {});
    return ran;
  }
  return next(e);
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

  // Claude Code refuses a whole module that names an event it does not know, as
  // `Interrupt` is before 2.1.335, so all of them are heard.
  on("classic.*", heardByHooks);

  on("turn.step", async function* ($, e, next) {
    // A subagent's loop is not the session's turn.
    if (e.agentId || announced) return yield* next(e);
    const step = { turnId: e.turnId, isOver: false, report: undefined };
    unannounced = step;
    // Told beside the model's request, so it costs the turn no time, and waited
    // for before the step ends, so the turn's next `Stop` comes after it.
    reportWork($, step);
    try {
      return yield* next(e);
    } finally {
      step.isOver = true;
      await step.report;
    }
  });

  on("turn.complete", async ($, e, next) => {
    const step = unannounced;
    if (e.turnId !== step?.turnId) return next(e);
    step.isOver = true;
    // An interrupt does not wait for the step's report, which could then be
    // stored after the turn's `Interrupt` with nothing to end what it began.
    // Nor would anything end a turn that is over with no `Stop`.
    if (!step.report || (e.reason === "answer" && !announced)) return next(e);
    announced = false;
    const reported = step.report.then(() => tellOfTurn($, "TurnCutShort", e.turnId));
    ending = Promise.allSettled([ending, reported]).then(() => {});
    const passed = await next(e);
    await reported;
    return passed;
  });
}
