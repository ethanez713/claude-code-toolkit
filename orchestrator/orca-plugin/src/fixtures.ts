import type { Board, Item } from './protocol'

export function item(fields: Partial<Item>): Item {
  return {
    ref: '#1',
    source: 'item',
    project: 'notes_app',
    kind: 'decide',
    where: 'anywhere',
    state: 'waiting',
    since: '2026-12-20',
    age: 12,
    gate: null,
    unblocks: null,
    snoozedUntil: null,
    thread: [],
    asks: false,
    group: 'answer',
    hint: '',
    minutes: null,
    body: 'Drop the welcome screen?',
    recommend: null,
    options: [],
    ...fields
  }
}

export const sample: Board = {
  waiting: 6,
  items: [
    item({
      ref: '#4', hint: 'Yes/no · 1 min', minutes: 1, recommend: 'Yes', unblocks: 'G4',
      body: 'Drop the welcome screen? Nobody has opened it since the redesign, and keeping it needs a migration.'
    }),
    item({
      ref: '#5', project: 'camera', hint: 'Choice · 2 min', minutes: 2, recommend: 'Seal at unlock',
      options: ['Seal at unlock', 'Live view only', 'Stay off'],
      body: 'What should the camera do after a restart, before the phone is unlocked? Sealed clips play only after you unlock it.',
      thread: [
        { by: 'user', text: 'What is sealing?', at: '2026-12-30T10:00:00Z', ask: true },
        { by: 'agent', text: 'Clips are encrypted until the phone is unlocked once.', at: '2026-12-30T11:00:00Z' }
      ]
    }),
    item({
      ref: '#6', project: 'camera', kind: 'check', where: 'both phones', group: 'phone', hint: 'Try on phones · 45 min', minutes: 45,
      body: 'Everything that needs the camera phone. Put both on the same Wi-Fi. 1) Live view opens upright and turns with the phone. 2) Switch lenses, restart, and the choice is kept. 3) Walk past in under a second: no alert. Pass: every number works.'
    }),
    item({
      ref: 'notes_app#G7', source: 'gate', gate: 'G7', kind: 'check', where: 'phone', group: 'phone', hint: 'Look · 2 min', minutes: 2,
      body: 'Does the new icon look clean with themed icons on?'
    }),
    item({
      ref: '#8', project: 'phone-battery', kind: 'desk', where: 'desk', group: 'desk', hint: 'Account/admin · 5 min', minutes: 5,
      body: 'Turn on the passkey in the account settings.'
    }),
    item({
      ref: '#9', kind: 'event', where: 'phone', group: 'later', hint: 'Real use',
      body: 'Next shop, use the list. Pass: nothing needs explaining.'
    }),
    item({ ref: '#10', state: 'answered', thread: [{ by: 'user', text: 'Yes', at: '2026-12-31T10:00:00Z' }] }),
    item({ ref: '#11', state: 'snoozed', snoozedUntil: '2027-02-01', body: 'Still want the door lock?' }),
    item({ ref: '#12', state: 'backlog', kind: 'backlog', group: 'desk', body: 'Long titles wrap badly in the list.' }),
    item({ ref: 'camera#git-dirty', source: 'git', state: 'repo', project: 'camera', kind: 'desk', group: 'desk', body: 'Uncommitted changes' })
  ]
}
