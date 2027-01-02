import { assert, test } from 'orca/testing'
import { item, sample } from './fixtures'
import { asMarkdown, byEffort, byProject, headline, matches, repliesFor } from './view'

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

test('a long item loses no words between its headline and the rest', () => {
  for (const body of [...sample.items.map((row) => row.body), 'word '.repeat(60).trim()]) {
    const { title, rest } = headline(body)
    assert.equal(`${title} ${rest}`.replaceAll('…', '').replace(/\s+/g, ' ').trim(), body)
  }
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
