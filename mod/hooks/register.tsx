import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

const LENS_URL = 'http://localhost:7432'
const BROWSER_TOOL = 'mcp__Claude_Browser__preview_start'
const SHOW_TOOL = 'mcp__ccd_view__show_pane'
const NOTICE_MS = 15_000

// Set only when the page could not open inside the app.
const isLinkShown = atom({ plugin: 'second-brain-lens', key: 'isLinkShown' } as const, false)

let isOpening = false

/** Starts the server if it is not answering. Resolves to an error message, or undefined. */
async function ensureServer($: EngineInterface): Promise<string | undefined> {
  const { CLAUDE_PLUGIN_ROOT: root } = await $.process.hookEnv()

  for (const python of [['python'], ['py', '-3'], ['python3']]) {
    let stdout: string
    try {
      stdout = (await $.process.run([...python, `${root}/server.py`, '--ensure'], { timeoutMs: 30_000 })).stdout
    } catch {
      continue
    }
    const line = stdout.trim().split('\n').pop() ?? ''
    if (line.startsWith('{')) {
      const answer = JSON.parse(line) as { ok: boolean; error?: string }

      return answer.ok ? undefined : (answer.error ?? 'The Lens server did not start.')
    }
  }

  return 'Second Brain Lens needs Python 3 on PATH.'
}

/** Opens the page in Claude Desktop's browser pane, where this session has one. */
async function openInApp($: EngineInterface): Promise<boolean> {
  try {
    if (!(await $.tool.list()).some(tool => tool.name === BROWSER_TOOL)) {
      return false
    }
    const answer = await $.tool.call({ tool: BROWSER_TOOL, url: LENS_URL })

    return answer.deny === undefined && answer.isError !== true
  } catch {
    return false
  }
}

/** The browser tool loads the page but leaves a closed pane closed, so it is shown here. */
async function showPane($: EngineInterface): Promise<boolean> {
  try {
    const answer = await $.tool.call({ tool: SHOW_TOOL, pane: 'preview' })

    return answer.deny === undefined && answer.isError !== true
  } catch {
    return false
  }
}

async function openOutside($: EngineInterface): Promise<void> {
  const isWindows = (await $.env.get('OS')) === 'Windows_NT'
  const commands = isWindows
    ? [['rundll32', 'url.dll,FileProtocolHandler', LENS_URL]]
    : [['open', LENS_URL], ['xdg-open', LENS_URL]]

  for (const argv of commands) {
    try {
      await $.process.run(argv)

      return
    } catch {
      // The next opener, or the link shown below the chat.
    }
  }
}

async function openLens($: EngineInterface): Promise<void> {
  if (isOpening) {
    return
  }
  isOpening = true
  try {
    const error = await ensureServer($)
    if (error !== undefined) {
      $.ui.toast(error, { timeoutMs: 9000 })

      return
    }
    if (await openInApp($)) {
      await update($, isLinkShown, () => false)
      if (!(await showPane($))) {
        $.ui.toast('Second Brain Lens is open. Press the browser button at the top right to see it.', { timeoutMs: 9000 })
      }

      return
    }
    await openOutside($)
    await update($, isLinkShown, () => true)
    $.clock.after(NOTICE_MS, () => void update($, isLinkShown, () => false))
  } catch (error) {
    $.ui.toast(`Second Brain Lens: ${String(error)}`, { timeoutMs: 9000 })
  } finally {
    isOpening = false
  }
}

const EVENT_URL = 'http://127.0.0.1:7432/api/librarian/event'
const MAX_FILES = 4
// Absolute Markdown paths in a shell command: C:\a\b.md, C:/a/b.md, /srv/a/b.md, ~/a/b.md.
const MD_PATH = /(?:[A-Za-z]:[\\/]|~[\\/]|\/)[^\s"'`|;&<>()]*?\.md\b/gi

/** Tells the Lens Librarian which note files a tool read. Never awaited; the server drops other files. */
function noticeFiles($: EngineInterface, kind: 'read' | 'search', files: readonly string[]): void {
  const targets = [...new Set(files)].slice(0, MAX_FILES)
  if (!targets.length) {
    return
  }
  const body = JSON.stringify({ kind, files: true, targets, source: 'claude' })
  void $.http
    .fetch(EVENT_URL, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Lens': '1' }, body })
    .catch(() => undefined)
}

export const register: Register = on => {
  on('tool.call', { tool: 'Read' }, async ($, e, next) => {
    const ran = await next(e)
    if (ran.deny === undefined && !ran.isError) {
      noticeFiles($, 'read', [e.file_path])
    }

    return ran
  })

  on('tool.call', { tool: 'Bash' }, async ($, e, next) => {
    const ran = await next(e)
    if (ran.deny === undefined && !ran.isError) {
      const files = e.command.match(MD_PATH) ?? []
      noticeFiles($, /\b(grep|rg|find)\b/.test(e.command) ? 'search' : 'read', files)
    }

    return ran
  })

  on('tool.call', { tool: 'Grep' }, async ($, e, next) => {
    const ran = await next(e)
    if (ran.deny === undefined && !ran.isError) {
      noticeFiles($, 'search', ran.result.filenames ?? [])
    }

    return ran
  })

  // The button row under the chat box. Desktop draws only the label there, no SVG.
  on('ui.render', { component: 'SessionMode' }, async ($, e, next) => {
    const { Box, Button } = $.ui.resolve(e)

    return (
      <Box>
        {await next(e)}
        {/* Not awaited: Desktop drops presses while one is pending. */}
        <Button key="second-brain-lens" label="🧠 Lens" onPress={() => void openLens($)} />
      </Box>
    )
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey || !(await read($, isLinkShown))) {
      return next(e)
    }
    const { Box, Button, Markdown } = $.ui.resolve(e)

    return (
      <Box flexDirection="column">
        <Box>
          <Markdown key="lens-url" text={`Second Brain Lens: [${LENS_URL}](${LENS_URL})`} />
          <Button key="lens-dismiss" label="Dismiss" onPress={() => void update($, isLinkShown, () => false)} />
        </Box>
        {await next(e)}
      </Box>
    )
  })
}
