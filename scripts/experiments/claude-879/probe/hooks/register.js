// The observing mod of the Issue #879 experiment. It writes what a mod sees of
// each turn, and of the hooks around it, metadata only, and changes nothing.
// `heard` numbers the events in the order they were heard, each in a file.
const DIRECTORY = "__SPIKE_HEARD__";
let heard = 0;

function tell($, event, phase, fields) {
  const record = { event, phase, heard: ++heard, at: Date.now(), ...fields };
  $.fs.write(`${DIRECTORY}/${String(heard).padStart(5, "0")}.json`, JSON.stringify(record)).catch(() => {});
}

// A settings hook's event, whose own hooks run between `begins` and `ends`.
async function around($, e, next) {
  const event = e.hook_event_name;
  const fields = { promptId: e.prompt_id, agentId: e.agent_id };
  tell($, event, "begins", fields);
  try {
    return await next(e);
  } finally {
    tell($, event, "ends", fields);
  }
}

export function register(on) {
  on("classic.SessionStart", around);
  on("classic.UserPromptSubmit", around);
  on("classic.Stop", around);
  on("classic.Interrupt", around);
  on("classic.StopFailure", around);
  on("prompt.submit", ($, e, next) => {
    tell($, "prompt.submit", "begins", { turnId: e.turnId, origin: e.origin.kind });
    return next(e);
  });
  on("turn.start", ($, e, next) => {
    tell($, "turn.start", "begins", { turnId: e.turnId, agentId: e.agentId });
    return next(e);
  });
  on("turn.step", async function* ($, e, next) {
    const fields = { turnId: e.turnId, agentId: e.agentId, index: e.index };
    tell($, "turn.step", "begins", fields);
    const step = yield* next(e);
    tell($, "turn.step", "ends", { ...fields, tools: step?.toolUses?.length ?? 0 });
    return step;
  });
  on("turn.complete", ($, e, next) => {
    tell($, "turn.complete", "begins", { turnId: e.turnId, agentId: e.agentId, reason: e.reason });
    return next(e);
  });
}
