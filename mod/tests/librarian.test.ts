import { expect, test } from 'claude-code/testing'

type Sent = { url: string; body: { kind: string; files: boolean; targets: string[] } }

/** Stands in for the engine: the tools answer, and every fetch is recorded. */
function engine(on: any): Sent[] {
  const sent: Sent[] = []
  on('http.fetch', (_: unknown, e: any) => {
    sent.push({ url: e.url, body: JSON.parse(e.init.body) })

    return { value: { status: 200, ok: true, headers: {}, text: '{"ok": true}' } }
  })
  on('tool.call', (_: unknown, e: any) => {
    if (e.tool === 'Grep') {
      return { result: { mode: 'files_with_matches', numFiles: 2, filenames: ['C:/store/a.md', 'C:/store/b.md'] } }
    }

    return { result: {} }
  })

  return sent
}

const settle = () => new Promise(done => setTimeout(done, 20))

test('a Read of a file tells the Librarian which file was read', async ($, on) => {
  const sent = engine(on)
  await $.tool.call({ tool: 'Read', file_path: 'C:\\work\\notes\\user.md' })
  await settle()

  expect(sent.map(s => s.url)).toEqual(['http://127.0.0.1:7432/api/librarian/event'])
  expect(sent[0].body).toEqual({ kind: 'read', files: true, targets: ['C:\\work\\notes\\user.md'], source: 'claude' })
})

test('a shell command sends the Markdown paths it names, and a search kind for grep', async ($, on) => {
  const sent = engine(on)
  await $.tool.call({ tool: 'Bash', command: 'cat "C:/work/store/fact/x.md"; ls /tmp' })
  await $.tool.call({ tool: 'Bash', command: 'grep -ril skill ~/notes/wiki/index.md' })
  await $.tool.call({ tool: 'Bash', command: 'git status' })
  await settle()

  expect(sent.map(s => [s.body.kind, s.body.targets])).toEqual([
    ['read', ['C:/work/store/fact/x.md']],
    ['search', ['~/notes/wiki/index.md']],
  ])
})

test('Grep sends the files it found as a search', async ($, on) => {
  const sent = engine(on)
  await $.tool.call({ tool: 'Grep', pattern: 'skill' })
  await settle()

  expect(sent.map(s => [s.body.kind, s.body.targets])).toEqual([['search', ['C:/store/a.md', 'C:/store/b.md']]])
})
