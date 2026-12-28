// A fixture-only OpenCode v2 plugin, installed beside Dashpot's for the
// Issue #526 run. At setup it reports what OpenCode offers a plugin to find
// the sessions a restarted service is already running: the sessions
// `ctx.session.list` gives for its location, with the times OpenCode records
// of each one's latest execution, and whether `ctx.session.wait` is still
// pending for each shortly afterwards. It then reports each execution event it
// receives, with the time OpenCode created it. It lives inside the service,
// so it sees what Dashpot's plugin could. The runner writes the sink URL in
// place of the placeholder below.
const SINK = "__SPIKE_SINK__";
const names = (value) => value && (typeof value === "object" || typeof value === "function") ? Object.keys(value).toSorted() : null;
const post = (record) => fetch(SINK + "/probe", { method: "POST", signal: AbortSignal.timeout(3000),
  body: JSON.stringify({ ...record, pid: process.pid, at: Date.now() }) }).catch(() => {});

export default {
  id: "fixture.probe",
  async setup(ctx) {
    const setupAt = Date.now();
    const location = ctx.location?.directory ?? null;
    const instance = `${process.pid}:${location}:${setupAt}`;
    const controller = new AbortController();
    (async () => {
      try {
        for await (const event of ctx.event.subscribe({ signal: controller.signal })) {
          if (!/^(session\.execution\.|permission\.)/.test(event?.type ?? "")) continue;
          post({ type: "event", instance, location, event: event.type, sessionID: event.data?.sessionID ?? null, created: event.created ?? null,
            sequence: event.durable?.seq ?? null, reason: event.data?.reason ?? null });
        }
      } catch {}
    })();
    (async () => {
      const listing = { type: "listing", instance, location, setupAt, version: ctx.app?.version ?? null, sessionKeys: names(ctx.session) };
      try {
        const answer = await ctx.session.list({ directory: location, limit: 200 });
        const items = answer?.data ?? answer ?? [];
        listing.listedAt = Date.now();
        listing.sessions = await Promise.all(items.map(async (item) => {
          const waiting = new AbortController();
          let settled = "pending";
          Promise.resolve(ctx.session.wait({ sessionID: item.id }, { signal: waiting.signal })).then(() => { settled = "resolved"; }, () => { settled = "rejected"; });
          await new Promise((resolve) => setTimeout(resolve, 250));
          const wait = settled;
          waiting.abort();
          return { id: item.id, parentID: item.parentID ?? null, location: item.location?.directory ?? null, busy: item.time?.busy ?? null,
            idle: item.time?.idle ?? null, outcome: item.outcome ?? null, wait };
        }));
      } catch (error) {
        listing.error = String(error?.message ?? error).slice(0, 300);
      }
      post(listing);
    })();
    return async () => controller.abort();
  },
};
