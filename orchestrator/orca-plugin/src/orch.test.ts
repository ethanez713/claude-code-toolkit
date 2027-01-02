import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, assert, beforeEach, mountWorker, test, type TestWorker } from 'orca/testing'
import { callOrch } from './orch'
import * as main from './worker'

const realHome = process.env.HOME
let home: string
let worker: TestWorker | undefined

function fakeOrch(script: string): void {
  const path = join(home, '.local/bin/orch')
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
