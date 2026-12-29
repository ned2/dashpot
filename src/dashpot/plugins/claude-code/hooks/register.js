// dashpot-managed-mod: claude-code
//
// Tells Dashpot when a permission prompt of this Claude Code session opens, and
// when none is open any more (ADR 0223). `session.state` says that the session
// waits, not which prompt or whose, so the session has one ask at most here.
// It observes and changes nothing: every event is passed on, and a helper that
// fails is only tried again at the next change.

const HELPER = "__DASHPOT_CLAUDE_CODE_HELPER__";
const HELPER_DEADLINE_MS = 10_000;
// A prompt that a person's own hook answers is open for some tens of
// milliseconds. One that is over within this time is nobody's to answer, and
// costs no helper run.
const SETTLE_MS = 1_000;

// Whether Dashpot was last told of an open prompt. `undefined` after a helper
// failed, which may or may not have written it.
let told = false;

const isAsking = (state) => state?.status === "waiting" && state.waitingFor === "permission prompt";

async function tell($, asking) {
  told = undefined;
  const event = {
    hook_event_name: asking ? "PermissionAsked" : "PermissionReplied",
    session_id: await $.session.id(),
    cwd: await $.session.cwd(),
    ask_id: "session",
  };
  const { exitCode } = await $.process.run([HELPER], { stdin: JSON.stringify(event), timeoutMs: HELPER_DEADLINE_MS });
  if (exitCode === 0) told = asking;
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
}
