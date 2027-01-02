import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, assert, beforeEach, mockHost, mountWorker, test, type TestWorker } from 'orca/testing'
import { callOrch } from './orch'
import * as main from './worker'

const realHome = process.env.HOME
let home: string
let worker: TestWorker | undefined

function fakeOrch(script: string, name = 'orch'): void {
  const path = join(home, '.local/bin', name)
  writeFileSync(path, `#!/bin/sh\n${script}\n`)
  chmodSync(path, 0o755)
}

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), 'orch-plugin-'))
  mkdirSync(join(home, '.local/bin'), { recursive: true })
  process.env.HOME = home
})
afterEach(async () => {
  await worker?.deactivate()
  worker = undefined
  process.env.HOME = realHome
  rmSync(home, { recursive: true, force: true })
})

test('the words reach orch exactly as typed', async () => {
  fakeOrch(`printf '{"ok":true,"echo":'; cat; printf '}'`)
  const request = { op: 'answer', text: `it's "$HOME" \`x\` 觉 %PATH% \\ done` }
  assert.deepEqual((await callOrch(request)).echo, request)
})

test('a refusal and a crash both reach the panel in words', async () => {
  fakeOrch(`echo '{"ok":false,"error":"no open item #9"}'`)
  await assert.rejects(callOrch({}), /^Error: no open item #9$/)
  fakeOrch('echo "boom" >&2; exit 1')
  await assert.rejects(callOrch({}), /orch did not answer: boom/)
})

test('loading the board puts the count in the status bar', async () => {
  fakeOrch(`echo '{"ok":true,"items":[],"waiting":3}'`)
  worker = await mountWorker(main)
  assert.deepEqual(await worker.request('board.get'), { items: [], waiting: 3 })
  const update = worker.host.callsOf('statusBar.update')[0] as { text: string }
  assert.equal(update.text, '3 orch')
  assert.deepEqual(worker.refusals, [])
})

test('a project missing from Orca is added once, then Claude starts with its answers', async () => {
  fakeOrch(`echo '{"ok":true,"path":"/home/me/my notes","git":true,"live":[]}'`)
  fakeOrch(`printf '%s|' "$@" >> "$HOME/added"; echo '{"ok":true}'`, 'orca')
  const row = {
    id: 'w1', kind: 'worktree', name: 'main', path: '\\\\wsl.localhost\\Ubuntu\\home\\me\\my notes', branch: 'main', hostId: 'runtime:x'
  }
  const host = mockHost({
    results: {
      'workspace.list': () => ({ workspaces: existsSync(join(home, 'added')) ? [row] : [], truncated: false }),
      'agent.launch': { terminalId: 't1' }
    }
  })
  worker = await mountWorker(main, { host })
  assert.deepEqual(await worker.request('project.place', { project: 'notes' }), { workspaceId: 'w1', live: [] })
  assert.equal(readFileSync(join(home, 'added'), 'utf8'), 'repo|add|--path|/home/me/my notes|--kind|git|--json|')
  assert.equal(host.callsOf('agent.launch').length, 0)
  await worker.request('project.start', { project: 'notes', workspaceId: 'w1' })
  const launch = host.callsOf('agent.launch')[0] as { workspaceId: string; prompt: string }
  assert.equal(launch.workspaceId, 'w1')
  assert.match(launch.prompt, /orch project notes/)
  assert.deepEqual(worker.refusals, [])
})
