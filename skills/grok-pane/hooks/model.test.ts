import { expect, test } from 'claude-code/testing'

import type { Job } from '../types'
import { consume, diffLabel, isAtEnd, isMine, pyQuote, rowsOf, statusOf, summaryOf, wrap } from './model'

const blank = (): Job => ({
  id: 'g1', dir: '/d', workdir: '/w', kind: 'implement', effort: 'high',
  repo: 'r', branch: 'b', startedAt: 0, status: 'running', tools: 0, entries: [],
})

const line = (update: object) => JSON.stringify({ params: { update } }) + '\n'

test('given a path with reserved characters when quoted then it matches python quote(safe="")', async () => {
  expect(pyQuote('/home/me/notes-app/.grok-jobs/ge4af02')).toBe(
    '%2Fhome%2Fme%2Fnotes-app%2F.grok-jobs%2Fge4af02',
  )
  expect(pyQuote("/a b/c(1)/d'e!/f*/~/é")).toBe('%2Fa%20b%2Fc%281%29%2Fd%27e%21%2Ff%2A%2F~%2F%C3%A9')
})

test('given chunked thoughts and a tool call when consumed then thoughts merge and the tool resolves', async () => {
  const job = blank()
  const text =
    line({ sessionUpdate: 'user_message_chunk', content: { text: 'brief' } }) +
    line({ sessionUpdate: 'agent_thought_chunk', content: { text: 'Plan ' } }) +
    line({ sessionUpdate: 'agent_thought_chunk', content: { text: 'it.' } }) +
    line({ sessionUpdate: 'tool_call', toolCallId: 't1', title: 'read_file', _meta: { 'x.ai/tool': { label: 'Read' } } }) +
    line({ sessionUpdate: 'tool_call_update', toolCallId: 't1', kind: 'read', title: 'Read `/x/y/Money.kt`', locations: [{ path: '/x/y/Money.kt' }] }) +
    line({ sessionUpdate: 'tool_call_update', toolCallId: 't1', status: 'completed' })

  consume(job, text, '')

  expect(job.tools).toBe(1)
  expect(job.entries).toEqual([
    { kind: 'thought', text: 'Plan it.' },
    { kind: 'tool', id: 't1', label: 'Read', title: 'Money.kt', status: 'ok' },
  ])
})

test('given a failed execute call when rendered then the row is marked failed and shows the command', async () => {
  const job = blank()
  consume(job,
    line({ sessionUpdate: 'tool_call', toolCallId: 't2', title: 'run_terminal_cmd', _meta: { 'x.ai/tool': { label: 'Run' } } }) +
    line({ sessionUpdate: 'tool_call_update', toolCallId: 't2', kind: 'execute', title: 'Execute `./gradlew test`' }) +
    line({ sessionUpdate: 'tool_call_update', toolCallId: 't2', status: 'failed' }), '')

  expect(rowsOf(job.entries, 60, false, true)).toEqual([{ text: '✗ Run ./gradlew test', tone: 'fail' }])
})

test('given a half-written final line when consumed then it is left for the next read', async () => {
  const job = blank()
  const whole = line({ sessionUpdate: 'agent_message_chunk', content: { text: 'ok' } })

  const carry = consume(job, whole + '{"params":{"upd', '')

  expect(job.entries).toEqual([{ kind: 'message', text: 'ok' }])
  expect(carry).toBe('{"params":{"upd')
})

test('given garbage lines when consumed then nothing throws and valid lines still apply', async () => {
  const job = blank()

  consume(job, 'not json\n{}\n' + line({ sessionUpdate: 'agent_message_chunk', content: { text: 'a' } }), '')

  expect(job.entries).toHaveLength(1)
})

test('given 900 tool calls when consumed then only the newest 800 entries are kept', async () => {
  const job = blank()
  let text = ''
  for (let i = 0; i < 900; i++) text += line({ sessionUpdate: 'tool_call', toolCallId: `t${i}`, title: 'x' })

  consume(job, text, '')

  expect(job.entries).toHaveLength(800)
  expect(job.entries[0]).toMatchObject({ id: 't100' })
  expect(job.entries[799]).toMatchObject({ id: 't899' })
  expect(job.tools).toBe(900)
})

test('given a long line when wrapped then every row fits the width', async () => {
  const rows = wrap('word '.repeat(40) + 'x'.repeat(50), 30)

  expect(rows.every(row => row.length <= 30)).toBe(true)
})

test('given job statuses when mapped then grok_out is an error and finished/partial are done', async () => {
  expect(statusOf({ status: 'running' })).toBe('running')
  expect(statusOf({ status: 'grok_out' })).toBe('error')
  expect(statusOf({ status: 'cancelled' })).toBe('cancelled')
  expect(statusOf({ status: 'partial' })).toBe('done')
  expect(statusOf({ status: 'finished' })).toBe('done')
})

test('given an edit diff when labelled then counts read as numbers and one file stays singular', async () => {
  expect(diffLabel({ mode: 'edit', diff_files: 1, diff_added: 4, diff_deleted: 1 })).toBe('+4 −1 in 1 file')
  expect(diffLabel({ mode: 'edit', diff_files: '2', diff_added: '12', diff_deleted: '3' })).toBe('+12 −3 in 2 files')
})

test('given no edit diff when labelled then the label is empty', async () => {
  expect(diffLabel({ mode: 'edit', diff_files: 0, diff_added: 4, diff_deleted: 1 })).toBe('')
  expect(diffLabel({ mode: 'edit', diff_files: 'nope', diff_added: 4 })).toBe('')
  expect(diffLabel({ mode: 'consult', diff_files: 2, diff_added: 12, diff_deleted: 3 })).toBe('')
})

test('given a summary when read then it is one trimmed line, or empty when not a string', async () => {
  expect(summaryOf({ summary: 'Parsed\n\nEU   decimals. ' })).toBe('Parsed EU decimals.')
  expect(summaryOf({ summary: 12 })).toBe('')
  expect(summaryOf({})).toBe('')
})

test('given sockets when matching then the socket decides, else cwd and start time', async () => {
  expect(isMine({ claude_socket: 'a' }, 'a', '/c', 0)).toBe(true)
  expect(isMine({ claude_socket: 'b', cwd: '/c', started_at: 9 }, 'a', '/c', 0)).toBe(false)
  expect(isMine({ cwd: '/c', started_at: 9 }, 'a', '/c', 5)).toBe(true)
  expect(isMine({ cwd: '/c', started_at: 1 }, 'a', '/c', 5)).toBe(false)
  expect(isMine({ cwd: '/other', started_at: 9 }, undefined, '/c', 5)).toBe(false)
})

const chatty = (): Job => {
  const job = blank()
  consume(job,
    line({ sessionUpdate: 'agent_thought_chunk', content: { text: 'First idea about parsing the money field.' } }) +
    line({ sessionUpdate: 'tool_call', toolCallId: 'a', title: 'x', _meta: { 'x.ai/tool': { label: 'Read' } } }) +
    line({ sessionUpdate: 'agent_thought_chunk', content: { text: 'Second idea. ' + 'long '.repeat(40) } }) +
    line({ sessionUpdate: 'agent_message_chunk', content: { text: 'm1\nm2\nm3\nm4' } }), '')
  return job
}

test('given thoughts that a message or tool followed when compact then none of them show', async () => {
  const rows = rowsOf(chatty().entries, 40, false, true)

  expect(rows).toHaveLength(2)
  expect(rows.some(row => /idea/.test(row.text))).toBe(false)
})

const thinking = (): Job => {
  const job = chatty()
  consume(job, line({ sessionUpdate: 'agent_thought_chunk', content: { text: 'Third idea. ' + 'word '.repeat(30) + 'newest' } }), '')
  return job
}

test('given a running job still thinking when compact then one labelled line shows the newest words', async () => {
  const rows = rowsOf(thinking().entries, 40, false, true)

  expect(rows).toHaveLength(3)
  const live = rows[rows.length - 1]
  expect(live.tone).toBe('dim')
  expect(live.text.startsWith('thinking · …')).toBe(true)
  expect(live.text.endsWith('newest')).toBe(true)
  expect(live.text.length).toBeLessThanOrEqual(40)
})

test('given a finished job whose last entry is a thought when compact then the thought is hidden', async () => {
  expect(rowsOf(thinking().entries, 40, false, false)).toHaveLength(2)
})

test('given a long message when compact then that one entry is cut to two lines ending in an ellipsis', async () => {
  const message = rowsOf(chatty().entries, 40, false, true).find(row => row.text.startsWith('m1'))

  expect(message?.text).toBe('m1\nm2…')
})

test('given the same entries when verbose then each entry is whole, one row apiece', async () => {
  const rows = rowsOf(chatty().entries, 40, true, true)

  expect(rows).toHaveLength(4)
  expect(rows.filter(row => row.text.startsWith('· '))).toHaveLength(2)
  expect(rows.map(row => row.text)).toContain('m1\nm2\nm3\nm4')
  const second = rows.find(row => row.text.startsWith('· Second'))
  expect(second?.text.length).toBeGreaterThan(40)
  expect(second?.text.includes('\n')).toBe(false)
})

test('given a window when asking if it sits at the end then the offset and the body cover the tree', async () => {
  expect(isAtEnd(0, 20, 20)).toBe(true)
  expect(isAtEnd(0, 20, 8)).toBe(true)
  expect(isAtEnd(5, 20, 25)).toBe(true)
  expect(isAtEnd(4, 20, 25)).toBe(false)
})

test('given a user message between two agent messages when consumed then they stay separate entries', async () => {
  const job = blank()

  consume(job,
    line({ sessionUpdate: 'agent_message_chunk', content: { text: 'A' } }) +
    line({ sessionUpdate: 'user_message_chunk', content: { text: 'B' } }) +
    line({ sessionUpdate: 'agent_message_chunk', content: { text: 'C' } }), '')

  expect(job.entries).toEqual([{ kind: 'message', text: 'A' }, { kind: 'message', text: 'C' }])
})

test('given a multi-line execute title when rendered then the tool row is a single line', async () => {
  const job = blank()
  consume(job,
    line({ sessionUpdate: 'tool_call', toolCallId: 'e', title: 'x', _meta: { 'x.ai/tool': { label: 'Run' } } }) +
    line({ sessionUpdate: 'tool_call_update', toolCallId: 'e', kind: 'execute', title: 'Execute `echo a\necho b`' }), '')

  expect(rowsOf(job.entries, 60, false, true)).toEqual([{ text: '… Run echo a echo b', tone: 'normal' }])
})
