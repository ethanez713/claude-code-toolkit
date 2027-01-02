import { afterEach, assert, mockHost, mount, test, type TestPanel } from 'orca/testing'
import { item, sample } from './fixtures'
import * as panel from './panel'
import type { Action, Item } from './protocol'

let view: TestPanel | undefined
afterEach(() => view?.unmount())

async function open(act: (action: Action) => Item, items = sample.items) {
  const sent: Action[] = []
  const host = mockHost({
    requests: {
      'board.get': () => ({ items, waiting: items.length }),
      'item.act': (action) => {
        sent.push(action)
        return act(action)
      }
    }
  })
  view = await mount(panel, { host })
  return { view, sent }
}

/** Presses the row, as a person does before answering. */
async function choose(view: TestPanel, text: RegExp) {
  await view.press({ role: 'button', text })
}

const answered = (ref: string) => item({ ref, state: 'answered' })

test('one press sends the recommended answer, and Undo takes it back', async () => {
  const { view, sent } = await open((action) =>
    action.op === 'answer' ? answered(action.ref) : sample.items[0]
  )
  assert.equal(view.find({ text: 'Yes (recommended)' }), null)
  await choose(view, /welcome screen/)
  await view.press({ text: 'Yes (recommended)' })
  assert.deepEqual(sent, [{ op: 'answer', ref: '#4', text: 'Yes' }])
  assert.equal(view.find({ text: 'Yes (recommended)' }), null)
  await view.press({ text: 'Undo' })
  assert.deepEqual(sent[1], { op: 'retract', ref: '#4' })
  await choose(view, /welcome screen/)
  assert.ok(view.find({ text: 'Yes (recommended)' }))
  assert.deepEqual(view.errors, [])
  assert.deepEqual(view.refusals, [])
})

test('typed words go with Enter, or along with the button pressed', async () => {
  const { view, sent } = await open((action) => answered(action.ref))
  await choose(view, /welcome screen/)
  await view.type({ label: 'Answer #4' }, 'only after the demo', { submit: true })
  await choose(view, /passkey/)
  await view.type({ label: 'Answer #8' }, 'used a security key')
  await view.press({ text: 'Done' })
  assert.deepEqual(
    sent.map((action) => action.text),
    ['only after the demo', 'Done: used a security key']
  )
})

test('a problem needs words before it is sent', async () => {
  const check = item({ ref: '#6', kind: 'check', group: 'phone' })
  const { view, sent } = await open((action) => answered(action.ref), [check])
  await choose(view, /welcome/)
  await view.press({ text: 'Problem' })
  assert.equal(sent.length, 0)
  assert.ok(view.find({ text: 'Type what went wrong first.' }))
  await view.type({ label: 'Answer #6' }, 'step 2 froze')
  await view.press({ text: 'Problem' })
  assert.equal(sent[0].text, 'Problem: step 2 froze')
})

test('a gate that becomes an item on answering is undone under its new ref', async () => {
  const gate = sample.items.filter((row) => row.source === 'gate')
  const { view, sent } = await open(() => answered('#90'), gate)
  await choose(view, /new icon/)
  await view.press({ text: 'Pass' })
  await view.press({ text: 'Undo' })
  assert.deepEqual(
    sent.map((action) => [action.op, action.ref]),
    [['answer', 'notes_app#G7'], ['retract', '#90']]
  )
})

test('answering opens the next item, so a run of answers needs no extra press', async () => {
  const { view } = await open((action) => answered(action.ref))
  await choose(view, /welcome screen/)
  await view.press({ text: 'Yes (recommended)' })
  assert.ok(view.find({ label: 'Answer #5' }))
  assert.equal(view.find({ label: 'Answer #4' }), null)
})

test('a failed send keeps the typed answer', async () => {
  const { view } = await open(() => {
    throw new Error('no open item #4')
  })
  await choose(view, /welcome screen/)
  await view.type({ label: 'Answer #4' }, 'keep me', { submit: true })
  assert.equal(view.valueOf({ label: 'Answer #4' }), 'keep me')
  assert.ok(view.find({ text: /no open item/ }))
})

test('all recommendations go only after the list is confirmed', async () => {
  const { view, sent } = await open((action) => answered(action.ref))
  await view.press({ text: 'Take all 2 recommendations' })
  assert.equal(sent.length, 0)
  await view.press({ text: 'Send all' })
  assert.deepEqual(
    sent.map((action) => [action.ref, action.text]),
    [['#4', 'Yes'], ['#5', 'Seal at unlock']]
  )
})

const sentItem = sample.items.filter((row) => row.state === 'answered')

async function openSent(live: string[]) {
  const launched: string[] = []
  const host = mockHost({
    requests: {
      'board.get': () => ({ items: sentItem, waiting: 0 }),
      'project.place': () => ({ workspaceId: 'w1', live }),
      'project.start': ({ project, workspaceId }) => {
        launched.push(`${project}@${workspaceId}`)
        return { started: true as const }
      }
    }
  })
  view = await mount(panel, { host })
  await view.select({ label: 'Items' }, 'sent')
  return { view, launched }
}

test('work starts on the press of a button, never by itself', async () => {
  const { view, launched } = await openSent([])
  assert.equal(launched.length, 0)
  await view.press({ text: 'Start Claude on this' })
  assert.deepEqual(launched, ['notes_app@w1'])
  assert.ok(view.find({ text: 'Claude started on notes_app.' }))
})

test('a project with an open session needs a second press', async () => {
  const { view, launched } = await openSent(['Widget fixes (idle)'])
  await view.press({ text: 'Start Claude on this' })
  assert.equal(launched.length, 0)
  assert.ok(view.find({ text: 'Widget fixes (idle)' }))
  await view.press({ text: 'Start anyway' })
  assert.deepEqual(launched, ['notes_app@w1'])
})
