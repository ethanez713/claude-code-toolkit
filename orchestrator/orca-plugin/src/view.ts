// What the panel shows for an item, worked out without drawing anything.
import type { Action, Item } from './protocol'

export type Section = { key: string; title: string; items: Item[]; open: boolean }
export type Reply = { label: string; text: string; needsWords?: boolean; recommended?: boolean }
export type GroupBy = 'effort' | 'project'

const EFFORTS: [Item['group'], string][] = [
  ['answer', 'Answer from here'],
  ['know', 'Only you know'],
  ['phone', 'On your phone'],
  ['desk', 'At your computer'],
  ['later', 'When it next happens']
]
const ELSEWHERE: [Item['state'], string][] = [
  ['snoozed', 'Snoozed'],
  ['backlog', 'Known flaws, nobody waiting'],
  ['runnable', 'Ready for an agent'],
  ['repo', 'Repos with loose work'],
  ['session', 'Live sessions'],
  ['other', 'Session endings to review']
]
const PREVIEW_MAX = 700
const UNKNOWN_MINUTES = 999

export const LATER = [
  { value: '1d', label: 'Tomorrow' },
  { value: '3d', label: 'In 3 days' },
  { value: '7d', label: 'In a week' },
  { value: '30d', label: 'In a month' }
]

const quickestFirst = (a: Item, b: Item) =>
  (a.minutes ?? UNKNOWN_MINUTES) - (b.minutes ?? UNKNOWN_MINUTES) || b.age - a.age

export function matches(item: Item, query: string): boolean {
  const haystack = `${item.ref} ${item.project} ${item.hint} ${item.body}`.toLowerCase()
  return query
    .toLowerCase()
    .split(/\s+/)
    .every((word) => haystack.includes(word))
}

export function byEffort(items: Item[]): Section[] {
  return EFFORTS.map(([group, title]) => ({
    key: group,
    title,
    items: items.filter((item) => item.group === group).sort(quickestFirst),
    open: group !== 'later'
  })).filter((section) => section.items.length > 0)
}

export function byProject(items: Item[]): Section[] {
  const order = EFFORTS.map(([group]) => group)
  return [...new Set(items.map((item) => item.project))]
    .map((project) => ({
      key: `project:${project}`,
      title: project,
      items: items
        .filter((item) => item.project === project)
        .sort((a, b) => order.indexOf(a.group) - order.indexOf(b.group) || quickestFirst(a, b)),
      open: true
    }))
    .sort((a, b) => b.items.length - a.items.length || a.title.localeCompare(b.title))
}

export function elsewhere(items: Item[]): Section[] {
  return ELSEWHERE.map(([state, title]) => ({
    key: state,
    title,
    items: items.filter((item) => item.state === state),
    open: state === 'snoozed'
  })).filter((section) => section.items.length > 0)
}

/** The whole text, or for the rare very long item its first sentences or steps. */
export function preview(body: string): { text: string; cut: boolean } {
  if (body.length <= PREVIEW_MAX) return { text: body, cut: false }
  const end = body.lastIndexOf('. ', PREVIEW_MAX)
  return { text: body.slice(0, end > 0 ? end + 1 : body.lastIndexOf(' ', PREVIEW_MAX)), cut: true }
}

export function summaryOf(section: Section): string {
  const minutes = section.items.reduce((total, item) => total + (item.minutes ?? 0), 0)
  return `${section.title} (${section.items.length}${minutes > 0 ? `, ${minutes} min` : ''})`
}

/** Numbered steps sit in one run of text on the board; give each its own line. */
export function asMarkdown(text: string): string {
  return text.replace(/\s+(?=\d{1,2}\)\s)/g, '\n\n').replace(/\s+(?=Pass: )/g, '\n\n')
}

export function repliesFor(item: Item): Reply[] {
  if (item.kind === 'decide') {
    const yesNo = /^yes\/no/i.test(item.hint) || /^(yes|no)$/i.test(item.recommend ?? '')
    const choices = item.options.length > 0 ? item.options : yesNo ? ['Yes', 'No'] : []
    const all = item.recommend && !choices.includes(item.recommend) ? [item.recommend, ...choices] : choices
    return all.map((choice) => ({ label: choice, text: choice, recommended: choice === item.recommend }))
  }
  if (item.kind === 'desk') return [{ label: 'Done', text: 'Done' }]
  if (item.kind === 'backlog') return [{ label: 'Fix it', text: 'Fix it' }]
  return [
    { label: item.kind === 'check' ? 'Pass' : 'Worked', text: 'Passed' },
    { label: 'Problem', text: 'Problem', needsWords: true }
  ]
}

export function withWords(reply: Reply, words: string): string {
  const typed = words.trim()
  return typed ? `${reply.text}: ${typed}` : reply.text
}

export function outcomeOf(action: Action): string {
  if (action.op === 'drop') return 'Dropped'
  if (action.op === 'snooze') return `Later: ${LATER.find((row) => row.value === action.until)?.label ?? action.until}`
  return action.op === 'ask' ? `Asked: ${action.text}` : `${action.text}`
}

export function undoOf(action: Action, ref: string): Action {
  if (action.op === 'drop') return { op: 'reopen', ref }
  return { op: action.op === 'snooze' ? 'snooze' : 'retract', ref }
}
