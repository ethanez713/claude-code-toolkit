import { execFile } from 'node:child_process'

const ORCH_API = 'PATH="$HOME/.local/bin:$PATH" exec orch api'
const TIMEOUT_MS = 60_000
const MAX_REPLY_BYTES = 8 * 1024 * 1024

function command(): [string, string[]] {
  const shell = ['sh', '-c', ORCH_API]
  // --exec skips the login shell, which would otherwise expand and re-quote the script.
  return process.platform === 'win32' ? ['wsl.exe', ['--exec', ...shell]] : [shell[0], shell.slice(1)]
}

/** One `orch api` call. The request travels on stdin, so no shell ever parses the user's words. */
export function callOrch(request: object): Promise<Record<string, unknown>> {
  const [file, args] = command()
  return new Promise((resolve, reject) => {
    const child = execFile(
      file,
      args,
      { timeout: TIMEOUT_MS, maxBuffer: MAX_REPLY_BYTES, windowsHide: true },
      (error, stdout, stderr) => {
        try {
          const reply = JSON.parse(stdout) as Record<string, unknown>
          if (reply.ok === true) resolve(reply)
          else reject(new Error(String(reply.error)))
        } catch {
          const reason = stderr.replaceAll('\0', '').trim().split('\n').pop()
          reject(new Error(`orch did not answer: ${reason || error?.message || 'empty reply'}`))
        }
      }
    )
    child.stdin?.on('error', () => {})
    child.stdin?.end(JSON.stringify(request))
  })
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
