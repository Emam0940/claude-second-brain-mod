<div align="center">

# Second Brain Lens v2.0 — The Librarian

**A living, visual, persistent memory for Claude Code: your own rules plus your whole book library, on your machine.**

![Version 2.0.0](https://img.shields.io/badge/version-v2.0.0-38BDF8?style=flat-square)
![Claude Code](https://img.shields.io/badge/Claude%20Code-%2B%20Desktop-D97757?style=flat-square)
![Zero-ML](https://img.shields.io/badge/search-Zero--ML-34D399?style=flat-square)
![SQLite FTS5](https://img.shields.io/badge/SQLite%20FTS5-%3C5ms-003B57?style=flat-square)
![100% Local](https://img.shields.io/badge/data-100%25%20Local-A78BFA?style=flat-square)
[![Open Source](https://img.shields.io/badge/Open%20Source-MIT-FBBF24?style=flat-square)](LICENSE)

[![The full galaxy: Core in the center, book clusters around it, colored bridges between disciplines](assets/Main.png)](https://github.com/Emam0940/claude-second-brain-mod/releases/download/v2.0.0/Second-Brain-Lens-v2.0-The-Librarian.mp4)

### [▶ Watch the 64-Second Demo Video (v2.0 — The Librarian)](https://github.com/Emam0940/claude-second-brain-mod/releases/download/v2.0.0/Second-Brain-Lens-v2.0-The-Librarian.mp4)

*Core in the center. Every book is a neuron. Every cluster is a discipline. Colored bridges join ideas across them.*

[Why](#why-this-mod-changes-claude) · [Two Layers](#the-two-layer-brain) · [Inside a Book](#inside-a-book) · [The Librarian](#meet-the-librarian) · [Retrieval](#how-retrieval-works) · [Open the Graph](#open-the-live-graph) · [Install](#install-and-upgrade) · [FAQ](#faq-and-troubleshooting)

</div>

---

## Why this mod changes Claude

Claude starts every session from zero. Second Brain Lens gives it a memory that stays.

- **One memory across every session.** Your personal **Orbs** (memory notes) and your entire **Book Library**, loaded as a small radar at the start of each session.
- **Teach Claude any discipline.** Hand it a book with `/book`, or write Orbs yourself. Claude then reasons from *your* curated books and *your* exact rules, not only from generic pre-training.
- **Scales without bloating context.** Designed for **100+ books** and thousands of Orbs. Claude loads a compact index and pulls only the Orbs a question needs.
- **100% local.** Plain Markdown and SQLite on your disk. No cloud account, no vector database, no embedding API bill.
- **Visible.** A live graph shows what Claude reads, writes and deletes, while it does it.

---

## The two-layer brain

One rule shapes everything: **what *you* think and what *authors* say are strictly isolated.**

```mermaid
flowchart LR
    subgraph CORE["Core — your personal brain"]
        C["Core Orbs<br/>rules · preferences · decisions · lessons"]
    end
    subgraph LIB["The Library — your knowledge galaxy"]
        B1["Book A<br/>L0 · L1 · L2 Orbs"]
        B2["Book B<br/>L0 · L1 · L2 Orbs"]
        B1 <-. colored cross-domain bridge .-> B2
    end
    Claude((Claude)) -->|memory_recall| C
    Claude -->|library_recall| LIB
    LIB == "Golden Spark: only what you adopt" ==> C
```

| | **Core** | **The Library** |
| --- | --- | --- |
| Holds | Your rules, conventions, preferences, project decisions, hard-won lessons | Books, one Orb network each, grouped in domain clusters |
| Written by | You and Claude | `/book` (and you, whenever you edit) |
| Searched by | `memory_recall`, which never reads a book | `library_recall`, with its own index per book |
| Authority | Your standing instructions | Reference material |

### Core: your personal brain, in the center

![The Core network: personal Orbs linked to each other, with The Librarian nearby](assets/Core.png)

*Core Orbs and their links. The small glowing cell is The Librarian.*

**Full control.** Create, inspect, edit, link or delete any Orb directly in the Lens. A save syncs to `MEMORY.md` and the SQLite index. Every Core Orb gets a real one-line description (up to 120 characters), so the index says what it holds.

**The four times Claude saves an Orb to Core:**

| # | Trigger | Example |
| --- | --- | --- |
| 1 | **Direct command** | "Remember that this project ships from `main`." |
| 2 | **Corrections and permanent rules** | "Never do X. Always do Y." |
| 3 | **Key decisions and lessons** | An architecture decision, a project fact, a fix that was hard to find |
| 4 | **The Golden Spark** (Book → Core) | *You* adopt a book's principle as your own rule. The new Core Orb keeps a `source_book_note` link back to it |

Books stay references until you promote something. Routine work writes nothing. Background distillation runs when a session ends or is compacted, not after every turn, and updates an existing Orb before it creates a new one.

### The Library: your outer knowledge galaxy

- **Domain clusters.** Strategy, Psychology, Engineering, Finance, Philosophy and any other field, each holding its own books. A book has one home cluster and may serve secondary ones.
- **Living neural view.** Every book is drawn like a **brain cell**, with dendrites and synaptic filaments branching around Core. Click a cluster, open a book, explore its whole web of Orbs.
- **Colored cross-domain bridges.** When books in different clusters share a deep foundation, a glowing curved bridge joins them, even if the shared discipline has no cluster of its own yet. Hover a bridge to see what joins the two books.

> [!IMPORTANT]
> **Strict anti-noise threshold.** A discipline counts for a book only when **at least 10% of its atomic Orbs, and never fewer than 3**, depend on it. At most 3 secondary disciplines and 3 bridges per book. A 2-page mention in a 400-page book never creates a link. Zero bridges is a valid result.

---

## Inside a book

![One ingested book unfolded in the graph: a central book hub, thematic pillar hubs and a dense web of atomic Orbs](assets/Example%20of%20a%20book.png)

*A real ingested book, **The 48 Laws of Power** (157 Orbs), unfolded in the graph. The glowing central **`L0`** Book Hub radiates into **`L1`** thematic pillar hubs (*Becoming and Sustaining Power*, *Handling Allies, Friends and…*, *Controlling Perception…*) and branches into a dense web of **`L2`** atomic Orbs.*

```text
/book "C:\Books\your-book.pdf"
```

PDF, EPUB, TXT, Markdown, or a folder of Markdown or text files. Any language.

> [!TIP]
> ### The `Copy as path` trick
> **Do NOT drag and drop a PDF or EPUB into the chat.** Dropping it pours raw pages straight into your main context.
> Copy the file's path and give it to `/book`:
>
> | System | How to copy the path |
> | --- | --- |
> | Windows 11 | **Right-click → Copy as path**, or select the file and press `Ctrl+Shift+C` |
> | Windows 10 | **`Shift` + right-click → Copy as path** |
> | macOS | Hold `Option`, **right-click → Copy … as Pathname** |
>
> Part of the file name also works: `/book` searches Downloads, Desktop and Documents. Add a cluster or colour after the path to choose it yourself.

### Why a 400-page book does not burn your main model quota

```mermaid
flowchart TD
    A["Your book file"] --> B["1 · book_extract.py<br/>extracts and chunks on disk<br/><b>0 LLM tokens</b>"]
    B --> C["Batches of at most ~25K estimated tokens"]
    C --> P["2 · Planner worker (Haiku)<br/>cluster, pillars, keywords"]
    P --> W["3 · One isolated Haiku worker per batch<br/>every request stays <b>under 100K tokens</b>"]
    W --> S["4 · Synthesis worker<br/>pillar hubs, playbook, links, bridges"]
    S --> G["5 · Finalization gate<br/>index · wikis · MEMORY.md · live recall test"]
    G --> L(["Book is live in the Library"])
    Main["Your main chat (Opus / Sonnet)<br/>reads only a small manifest"] -. dispatches .-> P
```

1. **Deterministic extraction.** A local Python script cuts the book into batches. No model is involved.
2. **Isolated `book-worker` agents on Claude Haiku.** Each handles one tightly scoped batch, engineered to stay under 100,000 tokens per worker request. Your main chat stays clean.
3. **A structured Orb hierarchy**, the one in the picture above:

| Tier | In the graph | What it holds |
| --- | --- | --- |
| **`L0`** — Book Hub and Radar | The central Orb | Core thesis and directory. Its trigger topics are listed in `MEMORY.md` |
| **`L1`** — Thematic Hubs and Playbooks | 3 to 6 pillar Orbs, plus an `action-playbook` and `contradictions-and-limits` | Concrete rules, mental models, decision triggers, anti-patterns |
| **`L2`** — Atomic Orbs and Evidence | 30 to 180+ Orbs, scaled to the book | One idea each, with evidence, verbatim passages and dense `[[wikilinks]]` |

Each atomic Orb is itself layered, so Claude reads only as deep as it needs: an **L0 abstract**, an **L1 actionable blueprint** and **L2 deep evidence**.

4. **Any language in, unified English Orbs out.** Arabic, German, French, Spanish, Japanese or anything else. Titles, abstracts, tags and playbooks are written in **English**, so full-text search and cross-book links work across a multilingual library. Quotes stay in the **original language** inside `passage` blocks (with an optional English gloss). File names handle umlauts and non-Latin scripts safely.
5. **Automated finalization gate.** `/book` reports success only after every Orb is indexed in SQLite FTS5, the cluster wiki pages are rebuilt, the book is listed in `MEMORY.md`, and a live `library_recall` finds it. Bridges are evaluated against the threshold at the same time.

Building a book uses model tokens, and a longer book uses more. Searching it afterwards uses no model to search.

---

## Meet The Librarian

<div align="center">

![The Librarian: a soft glowing cell reaching a filament toward an Orb](assets/The%20Librarian.png)

</div>

**The Librarian** is a living, glowing organism inside the graph. It shows **what Claude is doing inside its memory, in real time**, so retrieval stops being a black box and becomes something you can watch.

### A three-colour language

| Colour | Meaning |
| --- | --- |
| 🟢 **Green** | **Read, search, recall**: a passive lookup in Core or the Library |
| 🟡 **Golden yellow / amber** | **Edit, create, write**, and the **Golden Spark**: an insight carried from a book into Core |
| 🔴 **Red** | **Delete**: an Orb is removed |

### Behaviors you will see

- **Dives into books.** It travels from Core along luminous neural paths into a book's heart and reads its Orbs.
- **Cross-book transit.** It hops from Book A to Book B, across clusters, when one question draws on both authors.
- **`Follow` auto-camera.** The camera tracks and zooms with it. Move the camera yourself and Follow pauses for 20 seconds; click to resume at once, or switch it off.
- **Idle care.** When Claude is not touching memory, it drifts through the graph and tidies loose, floating Orbs.

It is drawn on a canvas in your browser. The animation uses no model tokens.

---

## How retrieval works

**Engine:** a local **SQLite FTS5** full-text index (BM25 ranking). **0 LLM tokens** are spent on searching.

| Measured on 4 books, 462 Orbs (one Windows 10 PC) | Median |
| --- | --- |
| Raw SQLite FTS5 query across all books | **~1.5 ms** |
| Full MCP tool round trip (opens indexes, checks files, ranks, answers) | **~35 ms** |
| Size of one `library_recall` answer (3 Orbs) | **~2,600 tokens** (estimated at 4 characters per token) |

So a question costs about **2,000 to 3,000 tokens** of surgical book rules, instead of 100,000+ tokens of raw PDF in the chat.

**Eager tool loading (`alwaysLoad`).** Setup marks the memory and library tools to load from the first turn, so Claude does not skip your brain because a tool was deferred. The definitions take about 1,400 tokens of context per session. An `alwaysLoad: false` that you set yourself is kept.

### How Claude reaches a book

```mermaid
sequenceDiagram
    participant You
    participant Claude
    participant Radar as MEMORY.md radar
    participant FTS as SQLite FTS5
    Note over Claude,Radar: SessionStart: a tiny catalog of books and domains
    You->>Claude: A question, in any language
    Claude->>Radar: Does it touch a listed book or domain?
    Claude->>FTS: library_recall with 3–5 English keywords
    FTS-->>Claude: Only the matching Orbs
    Claude-->>You: An answer grounded in your books
```

Under 10 books the radar lists each book. From 10 books on it lists one line per cluster, so it grows with your disciplines, not with every book. A question that matches nothing makes no library call.

### How Claude reaches Core

- **While Core is compact,** every Orb appears in `MEMORY.md` with its one-line description, and Claude opens the right one directly with `memory_read`, as deep as needed: abstract, outline, full.
- **Once Core grows past ~80 Orbs,** or earlier if the index outgrows its 8 KB budget and shows the truncation marker, Claude switches to the **same strategy it uses for books**: `memory_recall` with **3 to 5 English keywords**. Your personal brain keeps growing without growing your context.

---

## Open the live graph

### Option A: any browser

Open **<http://localhost:7432/>**. The Lens button starts the server. To start it by hand (safe to repeat; it replaces an outdated server):

```powershell
python mod/server.py --ensure --standalone
```

Use `python3` on macOS and Linux. The server listens on your computer only, and one started by the button stops when Claude closes.

### Option B: docked beside Claude Desktop (recommended)

**1.** Click the **`Lens`** button in the bottom toolbar.

![The Lens button in Claude Desktop's bottom bar, marked with a red arrow](assets/button.png)

**2.** Click the **browser (globe)** icon in the top-right header. The button usually opens the pane by itself; use the icon when it is closed.

<img src="assets/open-browser.jpg" alt="The globe icon in Claude Desktop's top-right header, marked with a red arrow" width="640">

**3.** Watch your brain think, next to the conversation.

![Claude Desktop with the chat on the left and the Second Brain Lens Library galaxy on the right](assets/actual-live.png)

---

## Power features

| Feature | What you get |
| --- | --- |
| **100% plain Markdown** | Every Orb is a real local `.md` file with YAML frontmatter and `[[wikilinks]]`. No lock-in, easy to back up with Git, readable in Obsidian |
| **Global and Local graph** | Zoom, pan, elastic dragging, neighbour highlighting, **Fit** to center |
| **Live search** (`Ctrl+K` / `⌘K`) | Core Orbs, books and clusters at once, with matches highlighted in the open Orb |
| **Editor** | Preview with clickable wikilinks and backlinks, raw edit, new Orb, delete with **Ctrl+Z**. A save never silently overwrites a file that changed on disk |
| **Library management** | Create books and clusters, rename and recolour them, move books between clusters, delete books to a local trash |
| **Live sync** | Files are checked every 2 seconds, so Claude's edits appear on their own |
| **Dream / Consolidate** | Built-in memory hygiene that keeps Core clean and connected. It runs a model, so it uses tokens, and it can merge or retire Orbs |
| **First run** | Five linked starter Orbs, then three questions that fill in your profile |

### What's new in v2.0.0

| | v1.x | **v2.0.0 — The Librarian** |
| --- | --- | --- |
| Books | Show external note folders | **`/book`** turns any book into an L0/L1/L2 Orb network |
| Book search | Claude read folders | **Isolated SQLite FTS5** per book, `library_recall` |
| Graph | One memory graph | **Neural galaxy**: Core, clusters, books as neurons |
| Across books | — | **Colored cross-domain bridges** with a strict threshold |
| Live activity | Green dot on changed files | **The Librarian**: green, amber, red, Golden Spark, Follow camera |
| Session start | Core index | Core index **plus Library radar** |
| Tools | Loaded on demand | **Eager** (`alwaysLoad`) |
| Large Core | Index only | **Keyword recall past ~80 Orbs** |

---

## Install and upgrade

**You need:** [Claude Code](https://docs.claude.com/claude-code) 2.1.330 or newer, git, [uv](https://docs.astral.sh/uv/) (or Python 3.12+ on PATH), and a system Python 3 for the Lens server. Tested on Windows 10; macOS and Linux use the same setup script.

> [!NOTE]
> **Safety and transparency.** [`scripts/setup.py`](scripts/setup.py) is plain Python you can read before running. It has **no telemetry**. It copies existing Claude config files to `~/.claude/backups/` before changing them. It uses the network to download Python packages, and runs a live check that calls Claude (`-NoLive` / `--no-live` skips it).

Clone into a **permanent** folder: the memory hooks point at it.

### Fresh install: Windows (PowerShell)

```powershell
git clone https://github.com/Emam0940/claude-second-brain-mod
cd claude-second-brain-mod
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

### Fresh install: macOS and Linux

```bash
git clone https://github.com/Emam0940/claude-second-brain-mod
cd claude-second-brain-mod
python3 scripts/setup.py install
```

### Upgrade from v1.x

Run these in your existing clone. Your Orbs are kept.

```powershell
git pull
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

```bash
git pull
python3 scripts/setup.py install
```

> [!IMPORTANT]
> **Restart Claude Desktop / Claude Code after installing or upgrading**, so the eager memory tools, the skills and the **Lens** button activate.

### Or let Claude do it

Paste this into a Claude Code session:

```text
Install Second Brain Lens for me from https://github.com/Emam0940/claude-second-brain-mod
Clone it into a permanent folder in my home directory (or git pull if I already have it).
Read scripts/setup.py, tell me in two lines what it changes, then run it
(Windows: scripts\install.ps1, otherwise: python3 scripts/setup.py install).
Verify with mem doctor --host claude-code (in engine/.venv) and check that
http://localhost:7432/api/health answers. Report anything that failed.
```

### What setup does

1. Builds the memory engine in `engine/.venv`.
2. Installs the `second-brain-lens`, `book-to-network` and `book` skills and the `book-worker` agent.
3. Registers the `SessionStart`, `SessionEnd` and `PreCompact` hooks and the memory MCP server with eager loading. Your other hooks are kept.
4. Copies any missing starter Orbs (never overwrites one) and adds a short memory rule to `~/.claude/CLAUDE.md` once.
5. Installs the **Lens** button and starts the server.

Running it again is safe.

---

## FAQ and troubleshooting

| Question or symptom | Answer |
| --- | --- |
| Can I drag the PDF into the chat? | Please don't. Use **Copy as path** with `/book`, so only the Haiku workers read it, batch by batch |
| `/book` cannot read my PDF | It needs `pymupdf` or `pypdf`; Claude installs `pymupdf` if both are missing |
| My book is not in English | It works. Orbs are written in English; quotes stay in the original language |
| The page does not open | Check port **7432** (Windows: `Get-NetTCPConnection -LocalPort 7432`; macOS/Linux: `lsof -i :7432`). The log is `second-brain-lens.log` in your temp folder |
| No **Lens** button, or tools missing | **Restart** Claude after install. Then check `claude plugin list` |
| Hooks or tools misbehave | `engine\.venv\Scripts\mem.exe doctor --host claude-code` (`engine/.venv/bin/mem` elsewhere). Do not add `--mcp` on Windows: that path comparison fails there |
| New memories have not appeared | They are written when a session ends or is compacted, and only if something durable was said |
| Orbs missing from search | Run `mem rebuild`. An Orb must sit in a type folder such as `reference/` and have the engine's frontmatter |
| I moved the repository | Run setup again from the new folder and follow the message it prints about the old entry |

---

## Architecture

```text
 Claude Code / Claude Desktop (Code tab)
   |            |                                  |
   | MCP tools  | hooks: SessionStart,             | "Lens" button (plugin in mod/)
   | memory_*   | SessionEnd, PreCompact           | starts the server, opens the page
   | library_*  |                                  |
   v            v                                  v
 +------------------------------+        +-----------------------------+
 | Memory engine and Library    |------->| Lens server  mod/server.py  |
 | engine/  (mem, mem-hook,     | live   | localhost:7432              |
 |           mem-mcp)           | events | loopback only               |
 +--------------+---------------+        +------+---------------+------+
                | reads and writes        reads/ |             |
                v                         writes |             v
 +------------------------------+                |   built-in browser
 | Markdown store               |<---------------+   or any browser
 | Core Orbs    + SQLite index  |
 | books/<slug> + own index     |
 +------------------------------+
```

| Folder | What it holds |
| --- | --- |
| `engine/` | Memory engine, MCP server, hooks, Library search |
| `mod/` | Lens page and server, and the button plugin |
| `skills/` | `second-brain-lens`, `book-to-network`, `book` |
| `agents/` | The `book-worker` agent |
| `scripts/` | Setup, PowerShell wrappers, `book_extract.py`, Obsidian import |
| `templates/vault-starter/` | The five starter Orbs |
| `assets/` | Screenshots |

<details>
<summary><b>Configuration, other note folders and Obsidian import</b></summary>

<br>

**Locations.** The memory store defaults to a folder in your home directory; `setup.py install --store <folder>` chooses another. `python scripts/book_extract.py store` prints the one in use. `CLAUDE_CONFIG_DIR` replaces `~/.claude`. `LENS_PORT` changes the server port (the button always opens 7432).

**Other note folders.** Show any folder of linked Markdown notes by listing it in `~/.claude/knowledge-networks.json`. These never mix into your memory.

```json
{ "networks": [ { "name": "Project Notes", "slug": "project-notes", "path": "~/notes/project" } ] }
```

**Import an Obsidian vault.** Preview first; `--dry-run` writes nothing and the vault is never modified. Then run it again without the flag and run `mem rebuild`.

```powershell
engine\.venv\Scripts\python.exe scripts\migrate_obsidian.py --vault "$HOME\MyVault" --dry-run
```

</details>

## Security and limits

- The server listens on loopback addresses only. It refuses unknown `Host` names, cross-site writes and paths outside a network folder, and writes only `.md` files.
- There is no password: any program on your computer can reach it while it runs.
- Your notes stay on disk. What Claude reads from them becomes part of your Claude conversation, like any other context.
- The page loads React from unpkg.com and fonts from Google Fonts, so it needs internet access or a browser cache that holds them.
- Notes over 1 MB are skipped. The editor does not rename files.

## Uninstall

Removes the server, the button and the skills. **Your Orbs stay.**

```powershell
powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1
```

```bash
python3 scripts/setup.py uninstall
```

Add `-All` (`--all`) to also remove the hooks, MCP server and `CLAUDE.md` rule. Only `-DeleteMemory` (`--delete-memory`) deletes your Orbs, and it asks you to type `DELETE` first.

## Develop

```bash
claude plugin validate mod
claude plugin test mod
python -m unittest discover -s mod/tests -p "test_*.py"
cd engine && uv run pytest
```

The plugin loads from `mod/`. After changing `server.py`, raise `VERSION` so the button replaces a running server.

## Credits and license

**React** (loaded from unpkg) runs the page. The graph interaction takes inspiration from Obsidian's graph view. Second Brain Lens is not affiliated with Obsidian or Anthropic.

MIT, see [LICENSE](LICENSE). Third-party code keeps its own license: see [NOTICE.md](NOTICE.md).
