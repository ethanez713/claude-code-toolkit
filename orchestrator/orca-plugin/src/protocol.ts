// What `orch api` speaks (orchestrator/api.py), and the panel <-> worker contract around it.

export type Entry = { by: 'user' | 'agent'; text: string; at: string; ask?: boolean }

export type Item = {
  ref: string
  source: string
  project: string
  kind: string
  where: string
  state:
    | 'waiting'
    | 'answered'
    | 'snoozed'
    | 'backlog'
    | 'closed'
    | 'repo'
    | 'runnable'
    | 'session'
    | 'other'
  since: string
  age: number
  gate: string | null
  unblocks: string | null
  snoozedUntil: string | null
  thread: Entry[]
  asks: boolean
  group: 'answer' | 'know' | 'phone' | 'desk' | 'later'
  hint: string
  minutes: number | null
  body: string
  recommend: string | null
  options: string[]
}

export type Board = { items: Item[]; waiting: number }

export type Action = {
  op: 'answer' | 'ask' | 'retract' | 'drop' | 'reopen' | 'snooze'
  ref: string
  text?: string
  until?: string
}

declare module 'orca' {
  interface PluginRequests {
    'board.get': { output: Board }
    'item.act': { input: Action; output: Item }
  }
  interface PluginPanelEvents {
    'board.changed': Board
  }
}
