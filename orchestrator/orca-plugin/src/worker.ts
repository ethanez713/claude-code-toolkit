import type { OrcaWorkerApi } from 'orca/worker'
import { callOrch, canAskQuietly } from './orch'
import type { Board, Item } from './protocol'

const REFRESH_MS = 5 * 60_000

let timer: ReturnType<typeof setInterval> | undefined

async function loadBoard(orca: OrcaWorkerApi): Promise<Board> {
  const { items, waiting } = (await callOrch({ op: 'board' })) as unknown as Board
  await orca.host
    .call('statusBar.update', { id: 'waiting', text: `${waiting} orch`, visible: waiting > 0 })
    .catch((error: Error) => orca.log(`status bar: ${error.message}`))
  return { items, waiting }
}

async function refreshQuietly(orca: OrcaWorkerApi): Promise<void> {
  try {
    if (await canAskQuietly()) orca.panels.post('board.changed', await loadBoard(orca))
  } catch (error) {
    orca.log(`refresh: ${(error as Error).message}`)
  }
}

export default function activate(orca: OrcaWorkerApi): void {
  orca.panels.handle('board.get', () => loadBoard(orca))
  orca.panels.handle('item.act', async (action) => (await callOrch(action)).item as Item)
  timer = setInterval(() => void refreshQuietly(orca), REFRESH_MS)
  void refreshQuietly(orca)
}

export function deactivate(): void {
  clearInterval(timer)
}
