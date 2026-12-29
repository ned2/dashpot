// A fixture-only global OpenCode v2 plugin for the Issue #659 run. Its
// `create.before` hook gives every shell one variable of its own. The runner
// writes the value in place of the placeholder below.
export default {
  id: "fixture.environment",
  async setup(ctx) {
    await ctx.shell.hook("create.before", (invocation) => { invocation.env.DASHPOT_SPIKE_PLUGIN = "__SPIKE_VALUE__"; });
  },
};
