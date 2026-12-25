import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { Job } from '../types'
import { clock, consume, diffLabel, isAtEnd, isMine, pyQuote, rowsOf, statusOf, summaryOf } from './model'

const PANE = 'grok'
const MAX_TABS = 9
const TICK_MS = 1000
const CONFIRM_MS = 5000
const IGNORED_RECHECK_MS = 30000
const FINISHED_RECHECK_MS = 5000
const ATTACH_SLACK_S = 5

const selected = atom({ plugin: 'grok-pane', key: 'selected' } as const, null)
const confirm = atom({ plugin: 'grok-pane', key: 'confirm' } as const, null)
const rev = atom({ plugin: 'grok-pane', key: 'rev' } as const, 0)
const verbose = atom({ plugin: 'grok-pane', key: 'verbose' } as const, false)

const GLYPH = { running: '●', done: '✓', error: '✗', cancelled: '⊘' } as const

type Tracker = { path: string | null; offset: number }

const utf8Length = (text: string): number => {
  let bytes = 0
  for (const ch of text) {
    const code = ch.codePointAt(0) as number
    bytes += code < 0x80 ? 1 : code < 0x800 ? 2 : code < 0x10000 ? 3 : 4
  }
  return bytes
}

const jobs = new Map<string, Job>()
const trackers = new Map<string, Tracker>()
const ignoredAt = new Map<string, number>()
const metaReadAt = new Map<string, number>()
let home = ''
let waiting = ''
const hidden = new Set<string>()
let mySocket: string | undefined
let cwd = ''
let sessionStartSec = 0
let isTicking = false
let lastRunning = -1
let pinned = true

const ordered = (): Job[] =>
  [...jobs.values()].sort((a, b) => a.startedAt - b.startedAt).slice(-MAX_TABS)

const pick = (chosen: string | null): Job | undefined => {
  const list = ordered()
  return (
    list.find(job => job.id === chosen) ??
    [...list].reverse().find(job => job.status === 'running') ??
    list[list.length - 1]
  )
}

const findTranscript = async ($: any, job: Job): Promise<string | null> => {
  const dir = `${home}/.grok/sessions/${pyQuote(job.workdir)}`
  let entries
  try {
    entries = await $.fs.list(dir)
  } catch {
    return null
  }
  const floorMs = (job.startedAt - ATTACH_SLACK_S) * 1000
  let best: { mtimeMs: number; path: string } | null = null
  for (const entry of entries) {
    if (entry.kind !== 'dir') continue
    const path = `${dir}/${entry.name}/updates.jsonl`
    const stat = await $.fs.stat(path).catch(() => undefined)
    if (stat && stat.mtimeMs >= floorMs && (!best || stat.mtimeMs > best.mtimeMs)) {
      best = { mtimeMs: stat.mtimeMs, path }
    }
  }
  return best ? best.path : null
}

const pull = async ($: any, job: Job): Promise<'idle' | 'same' | 'grew'> => {
  const tracker = trackers.get(job.id) as Tracker
  if (tracker.path === null) {
    tracker.path = await findTranscript($, job)
    if (tracker.path === null) return 'idle'
  }
  const stat = await $.fs.stat(tracker.path).catch(() => undefined)
  if (!stat || stat.size <= tracker.offset) return 'idle'
  const out = await $.process.run(['tail', '-c', `+${tracker.offset + 1}`, tracker.path])
  const end = out.stdout.lastIndexOf('\n') + 1
  if (end === 0) return 'idle'
  const before = JSON.stringify(job.entries)
  consume(job, out.stdout.slice(0, end), '')
  tracker.offset += utf8Length(out.stdout.slice(0, end))
  return JSON.stringify(job.entries) === before ? 'same' : 'grew'
}

const scan = async ($: any): Promise<{ changed: boolean; grew: boolean }> => {
  const root = `${home}/.local/state/grok-mcp/jobs`
  let dirs
  try {
    dirs = await $.fs.list(root)
  } catch {
    return { changed: false, grew: false }
  }
  const now = await $.clock.now()
  let changed = false
  let grew = false
  for (const dir of dirs) {
    if (dir.kind !== 'dir') continue
    const known = jobs.get(dir.name)
    const skipUntil = known
      ? known.status === 'running' ? 0 : (metaReadAt.get(dir.name) ?? 0) + FINISHED_RECHECK_MS
      : (ignoredAt.get(dir.name) ?? 0) + IGNORED_RECHECK_MS
    if (now < skipUntil) continue
    let meta
    try {
      meta = JSON.parse(await $.fs.read(`${root}/${dir.name}/meta.json`))
    } catch {
      continue
    }
    metaReadAt.set(dir.name, now)
    if (!isMine(meta, mySocket, cwd, sessionStartSec)) {
      ignoredAt.set(dir.name, now)
      continue
    }
    const status = statusOf(meta)
    let job = known
    if (!job) {
      job = {
        id: dir.name,
        dir: `${root}/${dir.name}`,
        workdir: String(meta.workdir ?? ''),
        kind: String(meta.kind ?? ''),
        effort: String(meta.effort ?? ''),
        repo: String(meta.repo_root ?? meta.cwd ?? '').split('/').pop() ?? '',
        branch: String(meta.branch ?? ''),
        startedAt: Number(meta.started_at) || now / 1000,
        status,
        tools: 0,
        entries: [],
      }
      jobs.set(job.id, job)
      trackers.set(job.id, { path: null, offset: 0 })
      changed = true
      if (status === 'running') {
        await update($, selected, () => job!.id)
        void openPane($, 'Grok')
      }
    } else if (job.status !== status) {
      job.status = status
      if (status === 'running') job.startedAt = Number(meta.started_at) || job.startedAt
      changed = true
    }
    const diff = status === 'running' ? undefined : diffLabel(meta) || undefined
    const summary = status === 'running' ? undefined : summaryOf(meta) || undefined
    if (job.diff !== diff || job.summary !== summary) {
      job.diff = diff
      job.summary = summary
      changed = true
    }
    try {
      if (job.workdir !== '') {
        const pulled = await pull($, job)
        if (pulled !== 'idle') changed = true
        if (pulled === 'grew') grew = true
      }
      job.note = undefined
    } catch {
      job.note = 'transcript unreadable'
    }
  }
  return { changed, grew }
}

const scrollToEnd = ($: any): Promise<unknown> =>
  Promise.resolve($.ui.scroll({ in: PANE, to: 'end' })).catch(() => undefined)

const openPane = async ($: any, title: string): Promise<void> => {
  const opened = await $.ui.open({ id: PANE, title })
  waiting = opened.isPlaced ? '' : String(opened.reason ?? '').slice(0, 90)
}

const hidePane = async ($: any): Promise<void> => {
  for (const job of jobs.values()) if (job.status === 'running') hidden.add(job.id)
  await $.ui.close({ id: PANE })
}

const tick = async ($: any): Promise<void> => {
  if (isTicking) return
  isTicking = true
  try {
    const { changed, grew } = await scan($)
    const running = ordered().filter(job => job.status === 'running')
    const panes = await $.ui.panes()
    const open = panes.find((pane: any) => pane.id === PANE)
    const isLastJobDone = lastRunning > 0 && running.length === 0
    if (open && isLastJobDone) {
      await $.ui.close({ id: PANE })
    } else if (open && running.length !== lastRunning) {
      void openPane($, running.length > 0 ? `Grok · ${running.length} running` : 'Grok')
    }
    lastRunning = running.length
    if (running.length > 0 && !(open && open.isPlaced)) {
      const lead = running[running.length - 1]
      const seconds = (await $.clock.now()) / 1000 - lead.startedAt
      $.ui.status(`grok ${lead.id} ${clock(seconds)} · ${lead.tools} tools · /grok${waiting ? ` (${waiting})` : ''}`)
    } else {
      $.ui.status(undefined)
    }
    if (changed || running.length > 0) await update($, rev, n => n + 1)
    if (grew && pinned) await scrollToEnd($)
  } finally {
    isTicking = false
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    home = (await $.env.get('HOME')) ?? ''
    mySocket = await $.env.get('CLAUDE_CODE_MESSAGING_SOCKET')
    cwd = e.cwd
    sessionStartSec = (await $.clock.now()) / 1000
    await $.command.register({
      name: 'grok',
      description: 'Show or hide the live Grok pane; /grok <job id> opens it on that job',
    })
    $.clock.every(TICK_MS, () => void tick($))

    return next(e)
  })

  on('ui.scroll', { component: 'Pane', requestId: PANE }, ($, e, next) => {
    if (e.origin.kind === 'person') pinned = isAtEnd(e.offset, e.bodyRows, e.contentRows)
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    const wanted = ordered().some(job => job.status === 'running' && !hidden.has(job.id))
    if (wanted) await openPane($, 'Grok')

    return next(e)
  })

  on('ui.close', ($, e, next) => {
    if (e.id === PANE && e.origin.kind === 'person') {
      for (const job of jobs.values()) if (job.status === 'running') hidden.add(job.id)
    }

    return next(e)
  })

  on('command.run', { command: 'grok' }, async ($, e) => {
    const wanted = e.args.trim()
    const target = wanted === '' ? undefined : ordered().find(job => job.id.startsWith(wanted))
    if (wanted !== '' && !target) return { text: `No Grok job "${wanted}" from this session.` }
    const panes = await $.ui.panes()
    const isOpen = panes.some(pane => pane.id === PANE && pane.isPlaced)
    if (wanted === '' && isOpen) {
      await hidePane($)
      return { text: 'Grok pane hidden. /grok shows it again.' }
    }
    if (target) await update($, selected, () => target.id)
    for (const job of jobs.values()) hidden.delete(job.id)
    await $.ui.open({ id: PANE, title: 'Grok', focus: true })

    return { text: 'Grok pane shown.' }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e)
    await read($, rev)
    const list = ordered()
    if (list.length === 0) {
      return (
        <Box flexDirection="column">
          <Text dimColor>No Grok jobs from this session yet.</Text>
        </Box>
      )
    }
    const job = pick(await read($, selected)) as Job
    const pending = await read($, confirm)
    const isVerbose = await read($, verbose)
    const rows = rowsOf(job.entries, e.props.bodyColumns, isVerbose, job.status === 'running')
    const elapsed = (job.status === 'running' ? (await $.clock.now()) / 1000 : job.startedAt) - job.startedAt
    const sub = [job.kind, job.effort, job.repo, job.branch, `${job.tools} tools`]
      .filter(part => part !== '')
      .join(' · ')

    return (
      <Box flexDirection="column">
        <Box>
          {list.map((one, index) => (
            <Button
              key={one.id}
              plain
              hotkey={String(index + 1)}
              variant={one.id === job.id ? 'primary' : 'secondary'}
              onPress={async () => {
                pinned = true
                await update($, selected, () => one.id)
                await scrollToEnd($)
              }}
            >
              {one.id} {GLYPH[one.status]}{' '}
            </Button>
          ))}
        </Box>
        <Text dimColor>
          {sub}
          {job.status === 'running' ? ` · ${clock(elapsed)}` : ` · ${job.status}`}
          {job.diff ? ` · ${job.diff}` : ''}
          {job.note ? ` · ${job.note}` : ''}
        </Text>
        {job.summary && <Text>{job.summary}</Text>}
        <Box>
          {job.status === 'running' && (
            <Button
              key="cancel"
              hotkey="c"
              label={pending === job.id ? 'Confirm cancel' : 'Cancel'}
              onPress={async () => {
                if (pending === job.id) {
                  await $.fs.write(`${job.dir}/cancel`, '1')
                  await update($, confirm, () => null)
                  return
                }
                await update($, confirm, () => job.id)
                $.clock.after(CONFIRM_MS, () => {
                  void update($, confirm, id => (id === job.id ? null : id))
                })
              }}
            />
          )}
          <Button
            key="verbose"
            hotkey="v"
            label={isVerbose ? 'Compact' : 'Verbose'}
            onPress={() => update($, verbose, isOn => !isOn)}
          />
          <Button key="min" hotkey="m" label="Hide" onPress={() => hidePane($)} />
        </Box>
        {rows.length === 0 && <Text dimColor>Waiting for Grok to start…</Text>}
        {rows.map(row => (
          <Text dimColor={row.tone === 'dim'} color={row.tone === 'fail' ? 'red' : undefined}>
            {row.text}
          </Text>
        ))}
      </Box>
    )
  })
}
