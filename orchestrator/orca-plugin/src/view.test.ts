import { assert, test } from 'orca/testing'
import { item, sample } from './fixtures'
import { asMarkdown, byEffort, byProject, matches, preview, repliesFor, summaryOf } from './view'

const waiting = sample.items.filter((row) => row.state === 'waiting')

test('effort groups run from quickest to answer to nothing to do now, quickest item first', () => {
  const sections = byEffort(waiting)
  assert.deepEqual(sections.map((section) => section.key), ['answer', 'phone', 'desk', 'later'])
  assert.deepEqual(sections[1].items.map((row) => row.minutes), [2, 45])
  assert.equal(sections[3].open, false)
})

test('project groups hold every item, biggest project first', () => {
  const sections = byProject(waiting)
  assert.deepEqual(sections.map((section) => section.title), ['notes_app', 'camera', 'phone-battery'])
  assert.equal(sections.flatMap((section) => section.items).length, waiting.length)
})

test('an item shows in full unless it is very long, and then it ends with a sentence', () => {
  const usual = 'Open the map. '.repeat(40).trim()
  assert.deepEqual(preview(usual), { text: usual, cut: false })
  const long = preview('Open the map and pinch it. '.repeat(60))
  assert.equal(long.cut, true)
  assert.match(long.text, /pinch it\.$/)
  assert.equal(long.text.includes('…'), false)
})

test('a section says how many items it holds and how long they take', () => {
  assert.equal(summaryOf(byEffort(waiting)[1]), 'On your phone (2, 47 min)')
  assert.equal(summaryOf(byEffort(waiting)[3]), 'When it next happens (1)')
})

test('numbered steps get their own lines', () => {
  assert.equal(asMarkdown('Do: 1) a 2) b. Pass: both'), 'Do:\n\n1) a\n\n2) b.\n\nPass: both')
})

test('buttons fit the kind of item, and an open question gets none', () => {
  assert.deepEqual(repliesFor(item({ kind: 'decide', hint: 'Yes/no · 1 min' })).map((reply) => reply.label), ['Yes', 'No'])
  assert.deepEqual(repliesFor(item({ kind: 'decide' })), [])
  assert.deepEqual(
    repliesFor(item({ recommend: 'Neither', options: ['A', 'B'] })).map((reply) => reply.label),
    ['Neither', 'A', 'B']
  )
})

test('the filter needs every word, in any order', () => {
  assert.equal(matches(sample.items[1], 'unlock camera'), true)
  assert.equal(matches(sample.items[1], 'camera battery'), false)
})
