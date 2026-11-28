# Second Brain Lens

**See, edit and grow the long-term memory of Claude Code as a live graph of plain Markdown notes, on your own computer.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/Python-3.12+-3776AB.svg)
![Claude Code and Claude Desktop](https://img.shields.io/badge/Claude%20Code-%2B%20Claude%20Desktop-D97757.svg)
[![Built on agent-memory](https://img.shields.io/badge/Built%20on-agent--memory-38BDF8.svg)](https://github.com/tigerless-labs/agent-memory)

![Second Brain Lens graph view: a dark force-directed graph of linked memory notes with a file tree on the left](assets/graph-view.png)

> **Built on [`agent-memory`](https://github.com/tigerless-labs/agent-memory) by [Tigerless Labs](https://github.com/tigerless-labs)** (MIT). Their engine does the remembering. Second Brain Lens adds a way to see it, edit it and set it up.

## Credits and attribution

Second Brain Lens would not exist without `agent-memory`. The engine in [`engine/`](engine/) is their work, vendored at commit `2648ba0` under its own [MIT license](engine/LICENSE). The few local changes are listed in [`engine/VENDORED.md`](engine/VENDORED.md).

One of them isolates the background memory worker from your own settings, so automatic distillation works alongside your existing plugins, hooks and `CLAUDE.md`.

| Upstream [`agent-memory`](https://github.com/tigerless-labs/agent-memory) provides | Second Brain Lens adds |
| --- | --- |
| Memory as local Markdown files, the single source of truth | An Obsidian-style interactive force-directed graph of those files |
| SQLite FTS5 / BM25 retrieval with tiered reads | A Markdown viewer and editor with `[[wikilinks]]` and Backlinks |
| MCP tools: `memory_recall`, `memory_read`, `memory_record`, `memory_correct`, `memory_supersede`, `memory_delete` and more | A Claude Desktop workflow: a bottom-bar **Lens** button that opens the page in the built-in browser |
| Claude Code lifecycle hooks that capture and distil conversations | A **Dream / Consolidate** button that runs in the background with no console window |
| `mem sleep` consolidation and value-based forgetting | A **Books** switcher for external knowledge networks, shown only when you have one |
| The `mem` command line and `mem doctor` | Starter notes, a skill with a 3-question onboarding, and one-command setup |

## Screenshots

![Graph view with 23 notes and their links, the Global and Local switch and the Fit control](assets/graph-view.png)

*Graph view: every note is a node and every link is an edge.*

![Note editor beside the graph, with the Wiki Index note open and its linked notes highlighted](assets/note-editor.png)

*Note editor: Preview or Edit the Markdown while the graph highlights the note's direct neighbours.*

## Why this exists

Claude Code forgets everything when a session closes. `agent-memory` fixes that with files and a search index, but a folder of files is hard to look at. Second Brain Lens shows what your assistant remembers, lets you correct it, and keeps it connected.

## Key features

- **Graph physics:** a built-in force simulation in the style of `d3-force` (no D3 library). Zoom toward the cursor, pan, drag nodes elastically, fade labels as you zoom out, hover to light up direct neighbours while the rest dims to 15%, switch between **Global** and **Local**, and **Fit** to center.
- **Editor:** formatted **Preview** with clickable `[[wikilinks]]` and Backlinks, raw **Edit**, **Save**, **+ New Note**, and delete with **Ctrl+Z** restore. A save never silently overwrites a file that changed after you opened it.
- **Token-efficient recall:** the skill tells Claude to search first, then open a note only as deep as needed: abstract, outline, full.
- **Live sync:** files are checked every 2 seconds. Notes that Claude Code just edited appear on their own, marked with a green dot.
- **Silent Dream / Consolidate:** runs `mem sleep` as a background job that the page polls, so no request times out and no terminal window flashes. It uses the reasoner set in your store's `config.toml` (by default your own Claude Code), so a pass can use model tokens and can merge or retire memories.
- **Clean graph:** engine logs in `dream-reports/` stay out of the graph and its counts, and stay readable from the **Tree**.
- **First run:** five linked starter notes (`wiki-index`, `user`, `soul`, `wiki-log`, `wiki-decision-log`), then Claude asks three questions and fills in your profile.
- **Plays well with Claude Desktop:** the button is a regular Claude Code plugin. The app is never patched, so app updates do not undo it.

## Option A: install with Claude Code (copy and paste)

Paste this into a Claude Code session. Replace `Emam0940` with your own account if you use a fork.

```text
Install Second Brain Lens for me from https://github.com/Emam0940/claude-second-brain-mod

1. Check that git, Claude Code and either uv or Python 3.12+ are available.
2. Clone the repository into a permanent folder in my home directory. The memory hooks
   point at this folder, so it must not be a temporary one.
3. Read scripts/setup.py and tell me in two lines what it will change. Then run it:
   Windows:      powershell -ExecutionPolicy Bypass -File scripts\install.ps1
   macOS/Linux:  python3 scripts/setup.py install
4. Verify with `mem doctor --host claude-code` (mem is in engine/.venv/Scripts on Windows,
   engine/.venv/bin elsewhere). It should end with status READY.
5. Verify that http://localhost:7432/api/networks answers with HTTP 200.
6. Read ~/.claude/skills/second-brain-lens/SKILL.md and run its first-run onboarding now:
   ask me the three questions one at a time, then fill in the user and soul notes.
   If the memory tools are not loaded in this session, use the mem command.
7. Tell me anything that failed, with its output. Do not skip a failed check.
```

## Option B: manual quick start

**You need:** [Claude Code](https://docs.claude.com/claude-code) 2.1.330 or newer, git, and [uv](https://docs.astral.sh/uv/) (or Python 3.12+ on PATH). The Lens server itself also needs a system Python 3.

### Windows (PowerShell)

```powershell
git clone https://github.com/Emam0940/claude-second-brain-mod
```

```powershell
cd claude-second-brain-mod
```

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

### macOS and Linux

```bash
git clone https://github.com/Emam0940/claude-second-brain-mod
cd claude-second-brain-mod
python3 scripts/setup.py install
```

Setup is tested on Windows 10. macOS and Linux use the same script but are not tested yet.

### What setup does

1. Builds the engine in `engine/.venv`.
2. Installs the `second-brain-lens` skill to `~/.claude/skills/`.
3. Registers the `SessionStart`, `Stop`, `SessionEnd` and `PreCompact` hooks and the `agent-memory` MCP server. Your other hooks are kept.
4. Removes the engine's older `agent-memory` skill, if present, after backing it up.
5. Copies the starter notes your store does not have yet. It never overwrites a note.
6. Adds a short memory rule to `~/.claude/CLAUDE.md`, once.
7. Installs the **Lens** button and starts the server.

Changed config files are backed up in `~/.claude/backups/`. Running setup again is safe. By default it runs the engine's live check, which calls Claude and uses a few model tokens; `--no-live` (`-NoLive` on Windows) skips it.

### Open the Lens

- **Claude Desktop (Code tab):** start a new session and press **🧠 Lens** under the chat box. It starts the server if needed and opens the page in the built-in browser.
- **Terminal or any browser:** open <http://localhost:7432> or <http://127.0.0.1:7432>.

Start the server without the button:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-lens.ps1
```

```bash
python3 mod/server.py --ensure
```

### Try it with sample notes first

This serves [`demo-vault/`](demo-vault/) on port 7433 and leaves your own memory alone. It needs no installation, only Python.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-lens.ps1 -Demo
```

```bash
AGENT_MEMORY_STORE="$PWD/demo-vault" LENS_PORT=7433 python3 mod/server.py --ensure
```

Add `-Stop` (Windows) or replace `--ensure` with `--stop` to stop it.

## Architecture

```text
 Claude Code / Claude Desktop (Code tab)
   |            |                                  |
   | MCP tools  | hooks: SessionStart, Stop,       | "Lens" button (plugin in mod/)
   | memory_*   | SessionEnd, PreCompact           | starts the server, opens the page
   v            v                                  v
 +------------------------------+        +-----------------------------+
 | agent-memory engine          |        | mod/server.py               |
 | engine/  (mem, mem-hook,     |<-------| localhost:7432              |
 |           mem-mcp)           |  mem   | loopback only               |
 +--------------+---------------+ rebuild+------+---------------+------+
                | reads and writes       reads/ |               |
                v                        writes |               v
 +------------------------------+               |   Claude Desktop built-in
 | Markdown vault               |<--------------+   browser, or any browser
 | ~/agent-memory-store         |
 | + SQLite index (a cache)     |
 +------------------------------+
                                  mod/server.py also reads and writes
 ~/.claude/knowledge-networks.json ---> your book folders (optional)
```

| Folder | What it holds |
| --- | --- |
| `engine/` | The vendored `agent-memory` engine |
| `mod/` | The web studio (`server.py`, `web/`) and the button plugin |
| `skills/` | The `second-brain-lens` skill |
| `templates/vault-starter/` | The five starter notes |
| `scripts/` | `setup.py`, the PowerShell wrappers, and `migrate_obsidian.py` |
| `demo-vault/` | Sample notes for a safe preview |
| `assets/` | Screenshots |

### Where it looks

No user path is built in. The memory store is the first of:

1. `AGENT_MEMORY_STORE` in the environment.
2. `env.AGENT_MEMORY_STORE` of the `agent-memory` MCP server in `~/.claude/settings.json`, `settings.local.json` or `~/.claude.json`.
3. The `--store` argument of the `mem-hook` command in `settings.json`.
4. `~/agent-memory-store`.

`mem` is the first that exists of: `AGENT_MEMORY_MEM`, `engine/.venv` in this repo, the folder of the configured `mem-mcp` or `mem-hook` command, and `mem` on PATH. `CLAUDE_CONFIG_DIR` replaces `~/.claude`. `LENS_PORT` changes the server's port (the button always opens 7432).

## Companion ecosystem: `book-to-network`

`book-to-network` (coming soon) turns a book into a folder of linked Markdown notes. Any tool, or you by hand, can register such a folder in `~/.claude/knowledge-networks.json`:

```json
{
  "networks": [
    { "name": "Deep Work", "slug": "deep-work", "path": "~/books/deep-work" }
  ]
}
```

| Field | Required | Meaning |
| --- | --- | --- |
| `path` | yes | The folder of Markdown notes. `~` works; a relative path is read from `~/.claude/`. |
| `name` | no | Shown in the list. Defaults to the folder name. |
| `slug` | no | The id in `/api/graph?network=<slug>`. Defaults to a slug of the name. |
| `source` | no | A short label shown under the name. |

A plain map also works: `{ "Deep Work": "~/books/deep-work" }`.

The **Books** tab is hidden by default. It appears once at least one registered folder exists. Picking a book reloads the graph and the tree from that folder; **Personal Memory** switches back. Book notes never mix into your memory.

## Import an Obsidian vault

Preview first; `--dry-run` writes nothing. The vault is never modified.

```powershell
engine\.venv\Scripts\python.exe scripts\migrate_obsidian.py --vault "$HOME\MyVault" --dry-run
```

Run it again without `--dry-run` to import, then `engine\.venv\Scripts\mem.exe rebuild`. On macOS and Linux use `engine/.venv/bin/`.

## Security and limits

- The server listens on loopback addresses only. It refuses unknown `Host` names, cross-site writes and paths outside a network folder, and writes only `.md` files.
- There is no password: any program on your computer can reach it while it runs.
- The page loads React from unpkg.com and fonts from Google Fonts, so it needs internet access or a browser cache that holds them.
- Notes over 1 MB are skipped. The editor does not rename files.
- Claude Desktop draws the row under the chat box as text, so the button is an emoji and a label.

## Uninstall

Removes the server, the button and the skill. Your notes stay.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1
```

```bash
python3 scripts/setup.py uninstall
```

The memory hooks and MCP server stay active. To remove them and the `CLAUDE.md` rule too, add `-All` (`--all`). Only `-DeleteMemory` (`--delete-memory`) deletes your notes, and it asks you to type `DELETE` first.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Memory tools or hooks do not work | `engine\.venv\Scripts\mem.exe doctor --host claude-code` (`engine/.venv/bin/mem` elsewhere) |
| The page does not open | Windows: `Get-NetTCPConnection -LocalPort 7432`. macOS/Linux: `lsof -i :7432`. The server log is `second-brain-lens.log` in your temp folder. |
| Notes are missing from search | `mem rebuild`. A note must sit in a type folder such as `reference/` and have the engine's frontmatter. |
| You moved the repository | Run `claude mcp remove agent-memory --scope user`, then setup again from the new folder. |
| No **Lens** button | Start a new session. Check `claude plugin list`. |

Do not add `--mcp` to `mem doctor` on Windows: the upstream check compares paths in a way that fails there even when the server is registered.

## Develop

```bash
claude plugin validate mod
claude plugin test mod
cd engine && uv run pytest
```

The plugin loads from `mod/` in this repository. After changing `server.py`, raise `VERSION` there so the button replaces a running server. To record a new plugin version, run `claude plugin update second-brain-lens@second-brain-lens`.

## Credits

- **[agent-memory](https://github.com/tigerless-labs/agent-memory)** by **[Tigerless Labs](https://github.com/tigerless-labs)**: the memory engine, MCP server, hooks and consolidation. MIT.
- **React** (loaded from unpkg) runs the page.
- The graph interaction takes its inspiration from Obsidian's graph view. Second Brain Lens is not affiliated with Obsidian, Anthropic or Tigerless Labs.

## License

MIT, see [LICENSE](LICENSE). The engine keeps its own license in [engine/LICENSE](engine/LICENSE); see [NOTICE.md](NOTICE.md).
