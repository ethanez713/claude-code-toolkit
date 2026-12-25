import type { Entry, Job } from '../types'

export const MAX_ENTRIES = 800
const UNRESERVED_ESCAPES: Record<string, string> = {
  '!': '%21',
  "'": '%27',
  '(': '%28',
  ')': '%29',
  '*': '%2A',
}

export const pyQuote = (text: string): string =>
  encodeURIComponent(text).replace(/[!'()*]/g, ch => UNRESERVED_ESCAPES[ch])

export const baseName = (path: string): string => path.slice(path.lastIndexOf('/') + 1)

const targetOf = (update: any): string => {
  const path = update.locations?.[0]?.path
  if (typeof path === 'string' && path !== '') return baseName(path)
  const title = String(update.title ?? '').replace(/`/g, '')
  return title.replace(/\s+/g, ' ').trim().replace(/^(Execute|Read|Edit|Search|Fetch) /, '')
}

export const stripAnsi = (text: string): string => text.replace(/\u001b\[[0-9;]*[A-Za-z]/g, '')

export const applyUpdate = (job: Job, update: any): void => {
  const kind = update?.sessionUpdate
  const last = job.entries[job.entries.length - 1]
  if (kind === 'agent_thought_chunk' || kind === 'agent_message_chunk') {
    const entryKind = kind === 'agent_thought_chunk' ? 'thought' : 'message'
    const text = stripAnsi(String(update.content?.text ?? ''))
    if (last && last.kind === entryKind && !job.isSealed) last.text += text
    else job.entries.push({ kind: entryKind, text })
    job.isSealed = false
  } else if (kind === 'user_message_chunk') {
    job.isSealed = true
  } else if (kind === 'tool_call') {
    job.tools += 1
    const meta = update._meta?.['x.ai/tool']
    job.entries.push({
      kind: 'tool',
      id: String(update.toolCallId),
      label: String(meta?.label ?? update.title ?? 'tool'),
      title: '',
      status: 'run',
    })
  } else if (kind === 'tool_call_update') {
    const entry = job.entries.find(
      (one): one is Extract<Entry, { kind: 'tool' }> =>
        one.kind === 'tool' && one.id === update.toolCallId,
    )
    if (!entry) return
    if (update.kind) entry.title = targetOf(update)
    if (update.status === 'completed') entry.status = 'ok'
    else if (update.status === 'failed') entry.status = 'fail'
  }
  if (job.entries.length > MAX_ENTRIES) job.entries.splice(0, job.entries.length - MAX_ENTRIES)
}

export const consume = (job: Job, chunk: string, carry: string): string => {
  const text = carry + chunk
  const end = text.lastIndexOf('\n') + 1
  for (const line of text.slice(0, end).split('\n')) {
    if (line === '') continue
    try {
      applyUpdate(job, JSON.parse(line)?.params?.update)
    } catch {
      // a partial or foreign line is skipped; the next complete line resyncs
    }
  }
  return text.slice(end)
}

const ICON = { run: '…', ok: '✓', fail: '✗' } as const

export type Row = { text: string; tone: 'dim' | 'normal' | 'fail' | 'ok' }

export const wrap = (text: string, width: number): string[] => {
  const columns = Math.max(8, width)
  const rows: string[] = []
  for (const raw of text.split('\n')) {
    let line = raw.replace(/\s+$/, '')
    if (line === '') {
      rows.push('')
      continue
    }
    while (line.length > columns) {
      let cut = line.lastIndexOf(' ', columns)
      if (cut < columns / 2) cut = columns
      rows.push(line.slice(0, cut))
      line = line.slice(cut).replace(/^\s+/, '')
    }
    rows.push(line)
  }
  return rows
}

const COMPACT_MESSAGE_LINES = 2

const ellipsize = (text: string, width: number): string =>
  text.length > width ? text.slice(0, Math.max(1, width - 1)) + '…' : text

const compactMessage = (text: string, width: number): string => {
  const lines = wrap(text, width)
  const shown = lines.slice(0, COMPACT_MESSAGE_LINES)
  if (lines.length > COMPACT_MESSAGE_LINES && shown.length > 0) {
    const last = shown.length - 1
    shown[last] = ellipsize((shown[last] ?? '') + '…', width)
  }
  return shown.join('\n')
}

const entryRow = (entry: Entry, width: number, verbose: boolean): Row => {
  if (entry.kind === 'tool') {
    const head = `${ICON[entry.status]} ${entry.label}${entry.title ? ' ' + entry.title : ''}`
    const tone = entry.status === 'fail' ? 'fail' : entry.status === 'ok' ? 'dim' : 'normal'
    return { text: ellipsize(head, width), tone }
  }
  if (entry.kind === 'thought') return { text: '· ' + entry.text.trim(), tone: 'dim' }
  return { text: verbose ? entry.text.trim() : compactMessage(entry.text.trim(), width), tone: 'normal' }
}

const THINKING = 'thinking · '

const liveThoughtRow = (text: string, width: number): Row => {
  const flat = text.replace(/\s+/g, ' ').trim()
  const room = Math.max(2, width - THINKING.length)
  const tail = flat.length > room ? '…' + flat.slice(-(room - 1)) : flat
  return { text: THINKING + tail, tone: 'dim' }
}

export const rowsOf = (entries: readonly Entry[], width: number, verbose: boolean, isLive: boolean): Row[] => {
  if (verbose) return entries.map(entry => entryRow(entry, width, true))
  const out = entries.filter(entry => entry.kind !== 'thought').map(entry => entryRow(entry, width, false))
  const last = entries[entries.length - 1]
  if (isLive && last?.kind === 'thought') out.push(liveThoughtRow(last.text, width))
  return out
}

export const isAtEnd = (offset: number, bodyRows: number, contentRows: number): boolean =>
  offset + bodyRows >= contentRows

export const clock = (seconds: number): string => {
  const total = Math.max(0, Math.floor(seconds))
  const mm = String(Math.floor(total / 60)).padStart(2, '0')
  const ss = String(total % 60).padStart(2, '0')
  return `${mm}:${ss}`
}

export const statusOf = (meta: any): Job['status'] => {
  const status = meta?.status
  if (status === 'running') return 'running'
  if (status === 'cancelled') return 'cancelled'
  if (status === 'error' || status === 'grok_out') return 'error'
  return 'done'
}

const numberOf = (value: unknown): number => {
  const parsed = typeof value === 'number' ? value : typeof value === 'string' ? Number(value) : NaN
  return Number.isFinite(parsed) ? parsed : 0
}

export const diffLabel = (meta: any): string => {
  if (meta?.mode !== 'edit') return ''
  const files = numberOf(meta?.diff_files)
  if (!(files > 0)) return ''
  const noun = files === 1 ? 'file' : 'files'
  return `+${numberOf(meta?.diff_added)} −${numberOf(meta?.diff_deleted)} in ${files} ${noun}`
}

export const summaryOf = (meta: any): string => {
  const summary = meta?.summary
  if (typeof summary !== 'string') return ''
  return summary.replace(/\s+/g, ' ').trim()
}

export const isMine = (
  meta: any,
  mySocket: string | undefined,
  cwd: string,
  sessionStartSec: number,
): boolean => {
  if (mySocket && meta?.claude_socket) return meta.claude_socket === mySocket
  return meta?.cwd === cwd && Number(meta?.started_at) >= sessionStartSec
}
