import { expect, mock, test } from 'claude-code/testing'

const ROOT = '/h/.local/state/grok-mcp/jobs'
const SESSIONS = '/h/.grok/sessions/%2Fwt%2Fgaaa'
const TRANSCRIPT = `${SESSIONS}/s1/updates.jsonl`

const line = (update: object) => JSON.stringify({ params: { update } }) + '\n'
const STREAM =
  line({ sessionUpdate: 'agent_thought_chunk', content: { text: 'Reading the parser.' } }) +
  line({ sessionUpdate: 'tool_call', toolCallId: 't1', title: 'read_file', _meta: { 'x.ai/tool': { label: 'Read' } } }) +
  line({ sessionUpdate: 'tool_call_update', toolCallId: 't1', kind: 'read', title: 'Read `/wt/Money.kt`', locations: [{ path: '/wt/Money.kt' }] }) +
  line({ sessionUpdate: 'tool_call_update', toolCallId: 't1', status: 'completed' })

const BASE_METAS: Record<string, object> = {
  gaaa: { id: 'gaaa', status: 'running', kind: 'implement', effort: 'high', repo_root: '/r/app', branch: 'grok/gaaa', workdir: '/wt/gaaa', cwd: '/r/app', started_at: 1000, claude_socket: 'mine' },
  gbbb: { id: 'gbbb', status: 'running', kind: 'implement', effort: 'high', repo_root: '/r/other', branch: 'grok/gbbb', workdir: '/wt/gbbb', cwd: '/r/other', started_at: 1000, claude_socket: 'theirs' },
}

let metas: Record<string, object> = BASE_METAS
let panes: { id: string; isPlaced: boolean }[] = []

const PANE = {
  plugin: 'grok-pane',
  component: 'Pane',
  requestId: 'grok',
  props: {
    title: 'Grok', isFocused: false, bodyColumns: 60, placement: 'dock',
    scroll: { offset: 0, bodyRows: 20 }, view: {},
  },
} as const

const tailFrom = (argv: readonly string[] | undefined): number => {
  const plus = argv?.find(arg => arg.startsWith('+'))
  const byte = plus === undefined ? 1 : Number(plus.slice(1))
  return Number.isFinite(byte) && byte > 0 ? byte - 1 : 0
}

const world = (
  on: any,
  writes: string[],
  opens: any[],
  statuses: (string | undefined)[],
  live?: { text: string },
) => {
  metas = JSON.parse(JSON.stringify(BASE_METAS))
  panes = []
  mock.env(on, { HOME: '/h', CLAUDE_CODE_MESSAGING_SOCKET: 'mine' })
  const clock = mock.clock(on, { now: 2_000_000 })
  const transcript = () => live?.text ?? STREAM
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('command.register', () => ({ value: { command: 'grok' } }))
  on('fs.list', (_: any, e: any) => {
    if (e.path === ROOT) return { value: Object.keys(metas).map(name => ({ name, kind: 'dir', size: 0, mtimeMs: 0, isLink: false })) }
    if (e.path === SESSIONS) return { value: [{ name: 's1', kind: 'dir', size: 0, mtimeMs: 0, isLink: false }] }
    return { value: [] }
  })
  on('fs.read', (_: any, e: any) => {
    const name = e.path.split('/').slice(-2)[0]
    return { value: JSON.stringify(metas[name]) }
  })
  on('fs.stat', (_: any, e: any) =>
    e.path === TRANSCRIPT
      ? { value: { kind: 'file', size: transcript().length, mtimeMs: 1_500_000, isLink: false } }
      : { value: { kind: 'file', size: 0, mtimeMs: 0, isLink: false } })
  on('fs.write', (_: any, e: any) => { writes.push(e.path); return { value: undefined } })
  on('process.run', (_: any, e: any) => ({
    value: { exitCode: 0, stdout: transcript().slice(tailFrom(e.argv)), stderr: '' },
  }))
  on('ui.panes', () => ({ value: panes }))
  on('ui.open', (_: any, e: any) => { opens.push(e); return { value: { isPlaced: true } } })
  on('ui.status', (_: any, e: any) => { statuses.push(e.text); return { value: undefined } })
  on('ui.scroll', () => ({}))

  return clock
}

for (const surface of ['terminal', 'desktop'] as const) {
  test(`given a running job of this session when ticked then the pane streams it and hides other sessions' jobs (${surface})`, async ($, on) => {
    const writes: string[] = []; const opens: any[] = []; const statuses: (string | undefined)[] = []
    const clock = world(on, writes, opens, statuses)

    await $.session.start({ cwd: '/r/app', surface, isInteractive: true })
    await clock.advance(1000)
    const ui = await $.ui.mount({ ...PANE, surface })

    expect(await ui.find({ key: 'gaaa' })).toBeDefined()
    expect(await ui.find({ key: 'gbbb' })).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: /✓ Read Money\.kt/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /Reading the parser/ })).toBeUndefined()
    expect(opens.some(open => open.id === 'grok')).toBe(true)
    expect(statuses.some(text => /^grok gaaa .* · 1 tools · \/grok$/.test(text ?? ''))).toBe(true)
    await ui.unmount()
  })
}

test('given a running job when cancel is pressed once then nothing is written, twice then the cancel file is', async ($, on) => {
  const writes: string[] = []
  const clock = world(on, writes, [], [])
  await $.session.start({ cwd: '/r/app', surface: 'terminal', isInteractive: true })
  await clock.advance(1000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })

  await ui.press({ key: 'cancel' })
  expect(writes).toEqual([])

  await ui.press({ key: 'cancel' })
  expect(writes).toEqual([`${ROOT}/gaaa/cancel`])
  await ui.unmount()
})

test('given a finished edit when mounted then the pane shows its diff and summary', async ($, on) => {
  const clock = world(on, [], [], [])
  Object.assign(metas.gaaa, {
    status: 'finished',
    mode: 'edit',
    diff_files: 2,
    diff_added: 12,
    diff_deleted: 3,
    summary: 'Parsed EU decimals.',
  })
  await $.session.start({ cwd: '/r/app', surface: 'terminal', isInteractive: true })
  await clock.advance(1000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })

  const header = await ui.find({ type: 'Text', text: /\+12 −3 in 2 files/ })
  const summary = await ui.find({ type: 'Text', text: /Parsed EU decimals\./ })
  expect(header?.text).toMatch(/· done · \+12 −3 in 2 files/)
  expect(summary?.text).toBe('Parsed EU decimals.')
  await ui.unmount()
})

test('given no jobs from this session when mounted then the pane says so', async ($, on) => {
  const clock = world(on, [], [], [])
  Object.keys(metas).forEach(name => { (metas[name] as any).claude_socket = 'someone-else' })
  await $.session.start({ cwd: '/r/app', surface: 'terminal', isInteractive: true })
  await clock.advance(1000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })

  expect(await ui.find({ type: 'Text', text: /No Grok jobs/ })).toBeDefined()
  await ui.unmount()
})

test('given two running jobs and an open pane when each finishes then the pane closes only after the last one', async ($, on) => {
  const closes: string[] = []
  const clock = world(on, [], [], [])
  on('ui.close', (_: any, e: any) => { closes.push(e.id); return { value: undefined } })
  ;(metas.gbbb as any).claude_socket = 'mine'
  await $.session.start({ cwd: '/r/app', surface: 'terminal', isInteractive: true })
  await clock.advance(1000)
  panes = [{ id: 'grok', isPlaced: true }]

  ;(metas.gaaa as any).status = 'finished'
  await clock.advance(1000)
  expect(closes).toEqual([])

  ;(metas.gbbb as any).status = 'finished'
  await clock.advance(1000)
  expect(closes).toEqual(['grok'])
})

test('given a running job and a closed pane when the person submits a prompt then the pane reopens, but not after they hid it', async ($, on) => {
  const opens: any[] = []
  const clock = world(on, [], opens, [])
  on('ui.close', () => ({ value: undefined }))
  on('prompt.submit', (_: any, e: any) => ({ text: e.text }))
  await $.session.start({ cwd: '/r/app', surface: 'terminal', isInteractive: true })
  await clock.advance(1000)
  opens.length = 0

  await $.prompt.submit({ text: 'continue' } as any)
  expect(opens.map(open => open.id)).toEqual(['grok'])

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'min' })
  opens.length = 0
  await $.prompt.submit({ text: 'again' } as any)
  expect(opens).toEqual([])
  await ui.unmount()
})

test('given more entries than the window when mounted then every entry is drawn', async ($, on) => {
  const steps = Array.from({ length: 40 }, (_, index) =>
    line({ sessionUpdate: 'tool_call', toolCallId: `t${index}`, title: 'x', _meta: { 'x.ai/tool': { label: `Step${index}` } } }),
  ).join('')
  const clock = world(on, [], [], [], { text: steps })
  await $.session.start({ cwd: '/r/app', surface: 'terminal', isInteractive: true })
  await clock.advance(1000)
  const ui = await $.ui.mount({
    ...PANE,
    surface: 'terminal',
    props: { ...PANE.props, scroll: { offset: 0, bodyRows: 5 } },
  })

  const drawn = await ui.findAll({ type: 'Text', text: /Step\d+/ })
  expect(drawn).toHaveLength(40)
  expect(drawn[0]?.text).toMatch(/Step0$/)
  expect(drawn[39]?.text).toMatch(/Step39$/)
  await ui.unmount()
})

test('given the engine cannot scroll when entries grow then the tick survives and the new row still draws, before and after the person scrolls up', async ($, on) => {
  const live = { text: STREAM }
  const clock = world(on, [], [], [], live)
  await $.session.start({ cwd: '/r/app', surface: 'terminal', isInteractive: true })
  await clock.advance(1000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const grow = async (id: string, label: string) => {
    live.text += line({ sessionUpdate: 'tool_call', toolCallId: id, title: 'x', _meta: { 'x.ai/tool': { label } } })
    await clock.advance(1000)
  }

  await grow('t8', 'Pinned')
  expect(await ui.find({ type: 'Text', text: /Pinned/ })).toBeDefined()

  await $.ui.scroll({ component: 'Pane', requestId: 'grok', offset: 0, by: -4, bodyRows: 8, contentRows: 40, origin: { kind: 'person' } })
  await grow('t9', 'Parked')
  expect(await ui.find({ type: 'Text', text: /Parked/ })).toBeDefined()
  await ui.unmount()
})
