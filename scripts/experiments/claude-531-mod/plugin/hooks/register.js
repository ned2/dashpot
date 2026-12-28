// The observing mod of the Issue #531 experiment. It writes each session.state
// it hears to a file of its own, numbered in the order heard, and changes
// nothing. SPIKE_MOD selects how it misbehaves, or how it hands the state on.
const instance = Math.random().toString(36).slice(2, 10)
let heard = 0
let helper = null

async function keep($, directory, record) {
  heard += 1
  const name = instance + '-' + String(heard).padStart(5, '0')
  await $.fs.write(directory + '/' + name + '.json', JSON.stringify({ ...record, instance, order: heard }))
}

// Hand one state on the way SPIKE_MOD names, and say how long that took.
async function carry($, mode, directory, line, file = '') {
  const began = performance.now()
  const log = directory + '/carried-' + instance + file
  if (mode === 'carry-fs') await $.fs.write(log, line)
  if (mode === 'carry-run') await $.process.run(['tee', '-a', log], { stdin: line + '\n' })
  if (mode === 'carry-python') await $.process.run(['python3', '-c', 'import json, sys; open(sys.argv[1], "a").write(sys.stdin.read())', log], { stdin: line + '\n' })
  if (mode === 'carry-open') {
    helper ??= $.process.open({ argv: ['tee', '-a', log] })
    await $.process.send({ token: (await helper).token, text: line + '\n' })
  }
  return performance.now() - began
}

export function register(on) {
  on('session.start', async ($, e, next) => {
    const directory = await $.env.get('SPIKE_STATES')
    const started = await next(e)
    await keep($, directory, { event: 'start', at: Date.now(), session: await $.session.id(), interactive: e.isInteractive, state: (await $.session.info()).state })
    return started
  })
  on('session.end', async ($, e, next) => {
    await keep($, await $.env.get('SPIKE_STATES'), { event: 'end', at: Date.now(), session: e.sessionId, reason: e.reason })
    return next(e)
  })
  on('session.state', async ($, e, next) => {
    const at = Date.now()
    const directory = await $.env.get('SPIKE_STATES')
    const mode = await $.env.get('SPIKE_MOD')
    const record = { event: 'state', at, session: await $.session.id(), status: e.status, waitingFor: e.waitingFor }
    if (mode?.startsWith('race-')) {
      // Five sent at once and none awaited, so that one can overtake another.
      // `$.fs.write` replaces the file, so each five get a file of their own.
      const file = mode === 'race-fs' ? '-' + String(heard + 1).padStart(5, '0') : ''
      for (let step = 1; step <= 5; step += 1) void carry($, 'carry-' + mode.slice(5), directory, String(heard * 5 + step), file)
    } else if (mode?.startsWith('carry-')) record.carried = await carry($, mode, directory, String(heard + 1))
    await keep($, directory, record)
    if (mode === 'throw') throw new Error('fixture')
    if (mode === 'hang') await new Promise(() => {})
    if (mode === 'spin') for (;;);
    if (mode === 'slow') await $.process.run(['sleep', '3'])
    if (mode === 'missing') await $.process.run(['/nonexistent/helper'])
    return next(e)
  })
}
