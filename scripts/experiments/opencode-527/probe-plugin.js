// A fixture-only OpenCode v2 plugin, installed beside Dashpot's for the
// Issue #527 run. It reports each execution, permission and form event it
// receives, by identity, OpenCode's own creation time and durable sequence,
// and never what an ask is about. At each permission event, and for every
// session of its location at setup, it reports the asks `ctx.permission.list`
// gives for the session. It lives inside the service, so it sees what
// Dashpot's plugin could. The runner writes the sink URL in place of the
// placeholder below.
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
    // The ids of the asks open in a session, or why they could not be read.
    const open = async (sessionID) => {
      try {
        const answer = await ctx.permission.list({ sessionID });
        return (answer?.data ?? answer).map((ask) => ask.id);
      } catch (error) {
        return String(error?._tag ?? error?.message ?? error).slice(0, 200);
      }
    };
    (async () => {
      try {
        for await (const event of ctx.event.subscribe({ signal: controller.signal })) {
          if (!/^(session\.(execution|deleted)|permission\.|form\.|question\.)/.test(event?.type ?? "")) continue;
          const data = event.data ?? {};
          const record = { type: "event", instance, location, event: event.type, eventID: event.id ?? null, sessionID: data.sessionID ?? data.form?.sessionID ?? null,
            created: event.created ?? null, sequence: event.durable?.seq ?? null, keys: names(data), reason: data.reason ?? null };
          if (event.type.startsWith("permission.")) Object.assign(record, { requestID: data.requestID ?? data.id ?? null, reply: data.reply ?? null, action: data.action ?? null,
            sourceKeys: names(data.source), eventLocation: event.location?.directory ?? null, open: await open(data.sessionID) });
          if (event.type.startsWith("form.")) Object.assign(record, { formID: data.form?.id ?? data.id ?? null, formKind: data.form?.metadata?.kind ?? null });
          post(record);
        }
      } catch {}
    })();
    (async () => {
      const listing = { type: "listing", instance, location, setupAt, permissionKeys: names(ctx.permission) };
      try {
        const answer = await ctx.session.list({ directory: location, limit: 200 });
        listing.sessions = await Promise.all((answer?.data ?? answer).map(async (item) => ({ id: item.id, parentID: item.parentID ?? null, open: await open(item.id) })));
      } catch (error) {
        listing.error = String(error?.message ?? error).slice(0, 300);
      }
      post(listing);
    })();
    return async () => {
      controller.abort();
      await post({ type: "cleanup", instance, location });
    };
  },
};
