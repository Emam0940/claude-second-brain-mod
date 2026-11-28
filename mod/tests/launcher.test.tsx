import { expect, mock, test } from 'claude-code/testing'

const BROWSER = 'mcp__Claude_Browser__preview_start'
const SHOW = 'mcp__ccd_view__show_pane'
const BUTTON = {
  plugin: 'second-brain-lens',
  surface: 'desktop',
  component: 'SessionMode',
  props: { modes: [] },
} as const
const BAND = {
  plugin: 'second-brain-lens',
  surface: 'desktop',
  component: 'AbovePrompt',
  props: {
    hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 10, bodyColumns: 80,
    scroll: { offset: 0, bodyRows: 10 }, view: {},
  },
} as const

type Seen = { runs: string[][]; opened: unknown[]; shown: unknown[]; toasts: string[] }

/** Stands in for the engine: the server launcher, the tool list and the browser tool. */
function engine(on: any, options: { hasBrowser: boolean; stdout?: string; canShow?: boolean }): Seen {
  const seen: Seen = { runs: [], opened: [], shown: [], toasts: [] }
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: '/plugin' } }))
  on('process.run', (_: unknown, e: any) => {
    seen.runs.push([...e.argv])

    return { value: { exitCode: 0, stdout: options.stdout ?? '{"ok": true, "started": true}\n', stderr: '' } }
  })
  on('env.get', () => ({ value: 'Windows_NT' }))
  on('tool.list', () => ({ value: options.hasBrowser ? [BROWSER, SHOW].map(name => ({ name, description: '' })) : [] }))
  on('tool.call', (_: unknown, e: any) => {
    if (e.tool === SHOW) {
      seen.shown.push(e.pane)

      return options.canShow === false ? { deny: 'no' } : { result: {} }
    }
    seen.opened.push(e.url)

    return { result: {} }
  })
  on('ui.toast', (_: unknown, e: any) => {
    seen.toasts.push(e.text)

    return { value: undefined }
  })
  mock.clock(on)
  on('ui.render', ($: any, e: any) => {
    const { Text } = $.ui.resolve(e)

    return <Text>engine</Text>
  })

  return seen
}

test('the button starts the server and opens the page in the app', async ($, on) => {
  const seen = engine(on, { hasBrowser: true })
  const ui = await $.ui.mount(BUTTON)

  await ui.press({ key: 'second-brain-lens' })

  expect(seen.runs).toEqual([['python', '/plugin/server.py', '--ensure']])
  expect(seen.opened).toEqual(['http://localhost:7432'])
  expect(seen.shown).toEqual(['preview'])
  await ui.unmount()

  const band = await $.ui.mount(BAND)
  expect(await band.find({ type: 'Markdown' })).toBeUndefined()
  await band.unmount()
})

test('without a browser pane it opens outside and shows the link', async ($, on) => {
  const seen = engine(on, { hasBrowser: false })
  const ui = await $.ui.mount(BUTTON)

  await ui.press({ key: 'second-brain-lens' })

  expect(seen.opened).toEqual([])
  expect(seen.toasts).toEqual([])
  expect(seen.runs[1]).toEqual(['rundll32', 'url.dll,FileProtocolHandler', 'http://localhost:7432'])
  await ui.unmount()

  const band = await $.ui.mount(BAND)
  expect(await band.find({ type: 'Markdown' })).toBeDefined()
  await band.press({ key: 'lens-dismiss' })
  expect(await band.find({ type: 'Markdown' })).toBeUndefined()
  await band.unmount()
})

test('a server that cannot start is reported and nothing opens', async ($, on) => {
  const seen = engine(on, { hasBrowser: true, stdout: '{"ok": false, "error": "port taken"}\n' })
  const ui = await $.ui.mount(BUTTON)

  await ui.press({ key: 'second-brain-lens' })

  expect(seen.toasts).toEqual(['port taken'])
  expect(seen.opened).toEqual([])
  await ui.unmount()
})

test('a pane that cannot be shown is reported with what to press', async ($, on) => {
  const seen = engine(on, { hasBrowser: true, canShow: false })
  const ui = await $.ui.mount(BUTTON)

  await ui.press({ key: 'second-brain-lens' })

  expect(seen.toasts.length).toBe(1)
  expect(seen.toasts[0]).toContain('browser button')
  await ui.unmount()
})
