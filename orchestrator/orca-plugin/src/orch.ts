import { execFile } from 'node:child_process'

const PATH = 'PATH="$HOME/.local/bin:$HOME/.orca/cli/bin:$PATH"'
const ORCH_API = `${PATH} exec orch api`
const ADD_PROJECT = `${PATH}; IFS= read -r path; IFS= read -r kind; exec orca repo add --path "$path" --kind "$kind" --json`
const TIMEOUT_MS = 60_000
const MAX_REPLY_BYTES = 8 * 1024 * 1024

function command(script: string): [string, string[]] {
  const args = ['-c', script]
  // --exec skips the login shell, which would otherwise expand and re-quote the script.
  return process.platform === 'win32' ? ['wsl.exe', ['--exec', 'sh', ...args]] : ['sh', args]
}

/** Runs a fixed script. Everything variable travels on stdin, so no shell parses it. */
function runJson(name: string, script: string, input: string): Promise<Record<string, unknown>> {
  const [file, args] = command(script)
  return new Promise((resolve, reject) => {
    const child = execFile(
      file,
      args,
      { timeout: TIMEOUT_MS, maxBuffer: MAX_REPLY_BYTES, windowsHide: true },
      (error, stdout, stderr) => {
        let reply: Record<string, unknown>
        try {
          reply = JSON.parse(stdout)
        } catch {
          const reason = stderr.replaceAll('\0', '').trim().split('\n').pop()
          reject(new Error(`${name} did not answer: ${reason || error?.message || 'empty reply'}`))
          return
        }
        if (reply.ok === true) resolve(reply)
        else reject(new Error(typeof reply.error === 'string' ? reply.error : `${name}: ${JSON.stringify(reply.error)}`))
      }
    )
    child.stdin?.on('error', () => {})
    child.stdin?.end(input)
  })
}

export function callOrch(request: object): Promise<Record<string, unknown>> {
  return runJson('orch', ORCH_API, JSON.stringify(request))
}

export async function addProjectToOrca(path: string, git: boolean): Promise<void> {
  await runJson('orca', ADD_PROJECT, `${path}\n${git ? 'git' : 'folder'}\n`)
}

/** False when asking `orch` would start a stopped WSL and take its memory back. */
export function canAskQuietly(): Promise<boolean> {
  if (process.platform !== 'win32') return Promise.resolve(true)
  return new Promise((resolve) => {
    execFile('wsl.exe', ['--list', '--running', '--quiet'], { windowsHide: true }, (error, stdout) =>
      // wsl.exe writes UTF-16 unless WSL_UTF8 is set.
      resolve(!error && stdout.replaceAll('\0', '').trim() !== '')
    )
  })
}
