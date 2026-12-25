export type Entry =
  | { kind: 'thought'; text: string }
  | { kind: 'message'; text: string }
  | { kind: 'tool'; id: string; label: string; title: string; status: 'run' | 'ok' | 'fail' }

export type Job = {
  id: string
  dir: string
  workdir: string
  kind: string
  effort: string
  repo: string
  branch: string
  startedAt: number
  status: 'running' | 'done' | 'error' | 'cancelled'
  tools: number
  entries: Entry[]
  note?: string
  diff?: string
  summary?: string
  isSealed?: boolean
}

declare module 'claude-code' {
  interface PluginState {
    'grok-pane': { selected: string | null; confirm: string | null; rev: number; verbose: boolean }
  }
}
