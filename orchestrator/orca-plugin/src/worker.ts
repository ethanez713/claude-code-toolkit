import type { OrcaWorkerApi } from 'orca/worker'
import { addProjectToOrca, callOrch, canAskQuietly } from './orch'
import type { Board, Item, Place } from './protocol'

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

function promptFor(project: string): string {
  return (
    `Run \`orch project ${project}\`. Apply each answer and close it with \`orch done\`, ` +
    'reply to each question with `orch note`, then proceed with the plan.'
  )
}

/** Orca on Windows may name a WSL folder by its network path. */
function linuxPath(path: string): string {
  return path.replace(/^[\\/]{2}wsl[^\\/]*[\\/][^\\/]+/i, '').replaceAll('\\', '/')
}

async function workspaceAt(orca: OrcaWorkerApi, path: string): Promise<string | undefined> {
  const { workspaces } = await orca.host.call('workspace.list')
  return workspaces.find((row) => linuxPath(row.path) === path)?.id
}

async function placeOf(orca: OrcaWorkerApi, project: string): Promise<Place> {
  const { path, git, live } = (await callOrch({ op: 'place', project })) as unknown as {
    path: string
    git: boolean
    live: string[]
  }
  let workspaceId = await workspaceAt(orca, path)
  if (!workspaceId) {
    await addProjectToOrca(path, git)
    workspaceId = await workspaceAt(orca, path)
  }
  if (!workspaceId) throw new Error(`Orca does not list ${path} yet. Open it in Orca once, then try again.`)
  return { workspaceId, live }
}

export default function activate(orca: OrcaWorkerApi): void {
  orca.panels.handle('board.get', () => loadBoard(orca))
  orca.panels.handle('item.act', async (action) => (await callOrch(action)).item as Item)
  orca.panels.handle('project.place', ({ project }) => placeOf(orca, project))
  orca.panels.handle('project.start', async ({ project, workspaceId }) => {
    await orca.host.call('agent.launch', { workspaceId, agent: 'claude', prompt: promptFor(project) })
    return { started: true as const }
  })
  timer = setInterval(() => void refreshQuietly(orca), REFRESH_MS)
  void refreshQuietly(orca)
}

export function deactivate(): void {
  clearInterval(timer)
}
