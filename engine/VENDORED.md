# Vendored engine

This folder is [tigerless-labs/agent-memory](https://github.com/tigerless-labs/agent-memory)
by Tigerless Labs, MIT licensed (see [LICENSE](LICENSE)), copied at commit `2648ba0`.

## Local changes

Second Brain Lens changes only how the Claude Code skill is chosen:

- `packages/adapters/.../setup.py`: when `skills/second-brain-lens/SKILL.md` exists next to the
  host settings, setup does not write the upstream skill.
- `packages/adapters/.../doctor.py`: that replacement skill passes the skill check when it names
  all six memory tools. The upstream skill is checked as before.
- The checked-in copy of the upstream skill (`skills/`) and the one test that compared it were
  removed. `mem skill` still prints the upstream text.
- `tests/unit/test_host_setup.py` covers the replacement skill.
- The "Skill" link at the top of `README.md` points to the replacement skill.
- `packages/executor/.../hosts.py`: the headless Claude Code worker starts with
  `--setting-sources ""`, so the user's hooks, plugins and `CLAUDE.md` do not load into it. With
  them, the worker acted on the conversation it was asked to record and submitted nothing. Only
  the login and routing settings (`env`, `apiKeyHelper`, AWS helpers) are carried over.
- `hosts.py` and `reasoners.py`: a temporary folder that Windows still holds open no longer fails
  the run.
- `tests/unit/test_claude_executor_isolation.py` covers both.
- `packages/core/.../prompts.py`: the conversation reaches the Write executor between
  `<conversation_transcript_to_archive>` tags, as historical data to extract facts from, and the
  task is restated after it. Tags inside the conversation are defused.
- `packages/core/.../agentic.py`: a tool executor that ends without ever calling
  `submit_operations` is asked once more, to file its memories or to submit a single `skip`. A
  refused submission is not asked again.
- `tests/unit/test_distill_framing.py` covers both.
- `packages/core/.../prompts.py`: the Write prompt carries a high-signal filter (lasting
  preferences and constraints, major decisions, non-obvious fixes, new projects), asks for an
  existing memory to be updated or superseded before a new one is made, and treats a single `skip`
  as a normal result. The texts that asked for every possible memory and at least one event per
  conversation were rewritten, here and in the default `event` schema (`schema.py`).
  `tests/unit/test_distill_high_signal.py` covers it.
- `packages/adapters/.../moments.py`: Claude Code's `Stop` event is no longer installed or acted
  on, so distillation runs on `SessionEnd` and `PreCompact` only. Tests that used `Stop` for
  Claude Code now use another boundary.

- `packages/mcp/.../librarian.py` and `server.py`: after `memory_recall`, `memory_read`,
  `memory_record`, `memory_correct`, `memory_supersede` or `memory_delete` answers, the MCP server
  sends one local notice (`search`, `read`, `create`, `edit` or `delete`, with the note path or
  name and the store folder) to `http://127.0.0.1:7432/api/librarian/event`, where Second Brain
  Lens animates it. It runs on a daemon thread with a 50 ms timeout, never retries, and fails
  silently when Lens is not running; the tool result is unchanged. `LENS_PORT` changes the port and
  `AGENT_MEMORY_LIBRARIAN=0` turns it off. Lens drops notices for any other store.
  `tests/unit/test_mcp_librarian.py` covers it.

- `packages/adapters/.../transcript.py`: the Write executor reads only what the person and the
  assistant said. Tool calls and tool results (file contents, command output) and Claude Code's
  bookkeeping entries (`api-request-blob`, attachments) are left out. With them, the executor
  saved the text of a file the assistant had only read as a new memory, and retired the imported
  note it came from. `tests/unit/test_transcript_conversation_only.py` covers it.
- `packages/core/.../duplicates.py` and `toolkit.py`: `submit_operations` refuses a memory whose
  body repeats an existing active memory (`write.duplicate_overlap`, default 0.6 of its five-word
  runs), and a supersede that only copies a memory imported from the person's notes (author
  `obsidian-migration`). `tests/unit/test_write_duplicates.py` covers it.
- `packages/core/.../prompts.py`: the high-signal filter says that text read from a file, a note
  or the store gives skip, and that an imported memory changes only when the person says so.

- `packages/core/.../prompts.py`: a hard budget (at most two operations in a batch, default
  `skip`) and a merge-first rule (one topic is at most one note; no notes for single-file patch
  quirks or tool output; a permanent cross-project rule becomes one bullet in the lessons note).
  The plain distill prompt carries the same budget. `tests/unit/test_distill_high_signal.py` covers it.

- `packages/core/.../library.py`, `paths.py`, `injection.py`: the Library. Book networks live in
  `<store>/books/<book-slug>/` (concept notes, optional `book.json`, and a private SQLite FTS5
  cache in `<book>/.index/library.db`, rebuilt when a note changes). `books` is a reserved
  directory, so Core indexing, recall and `MEMORY.md` never see book notes. SessionStart
  injection appends a one-line-per-book catalog after `MEMORY.md`, and nothing when there are no
  books.
- `packages/mcp/.../tools.py`: two new tools, `library_list` and `library_recall(book, query,
  limit=3)` (L0 abstract and L1 blueprint of the best concept notes of one book). `memory_record`,
  `memory_correct` and `memory_supersede` accept `source_book_note: "<book-slug>/<note-slug>"`;
  record and correct keep it as a provenance excerpt.
- `packages/mcp/.../librarian.py`: `library_recall` sends `book_open` then `library_read`; a write
  with `source_book_note` sends `extract_spark` (book and note named) instead of `create`/`edit`, with
  `delivery`: `birth_note` for `memory_record`, `inject` for `memory_correct` and `memory_supersede`, or
  the optional `delivery_mode` argument of those three tools.
  `tests/unit/test_library.py` covers the Library.
- Library clusters (Phase 2), in `library.py`, `tools.py` and `librarian.py`: a book keeps one
  primary cluster plus optional `secondary_clusters` and `keywords` in `book.json`; folders under
  `books/` whose name starts with `_` are never books. SessionStart injection is an adaptive radar:
  nothing with no books, one line per book (grouped by cluster) under 10 books, one line per active
  cluster (book count, related count, aggregated keywords) from 10 books on. `library_recall` takes
  `book` and `cluster` as optional filters: with neither it ranks notes across every book's FTS5
  index by BM25 (pillars slightly boosted); a cluster filter also searches books that list it as a
  secondary cluster. Each hit names its book and cluster. New tools `library_cluster_wiki(cluster)`
  and `library_read(book, note)`. A generated Cluster Wiki per active cluster lives in
  `books/_clusters/<cluster>.md` (`rebuild_wikis`, no model call); a secondary cluster no book calls
  home makes no cluster and no wiki. Note scanning uses one directory listing per folder instead of a
  stat per file. The Librarian notice of a recall opens each book the hits came from, in rank order
  (up to 3). `tests/unit/test_library_clusters.py` covers it.
- Library section in the `MEMORY.md` file (`library.py`, `memory_md.py`, `injection.py`): every
  `MEMORY.md` write appends the current Library catalog as its last section, and
  `refresh_memory_index` rewrites only that section, so a new book is listed in the file without a
  full rebuild. Injection drops the stored section and appends a fresh catalog, so it is never
  doubled. `tests/unit/test_library_memory_md.py` covers it.
- Library radar prompt (`library.py` `RADAR_RULES`, shared by both radar headers; `tools.py` `library_recall`
  description): a mandatory rule not to answer from pre-training. A question overlapping a listed book, cluster,
  or the adjacent real-world scenario it implies calls `library_recall` first (not `memory_recall`), even for
  books the model knows, because notes hold user-edited personal rules. Query with 3 to 5 English keywords;
  no overlap means zero `library_*` calls. The radar says nothing about tool deferral: loading the tools
  upfront is host configuration (Claude Code: `alwaysLoad` on the `agent-memory` MCP server entry, written
  by both installers). The radar is domain-agnostic: it names no domains. Radar descriptions clip to `summary_max_chars` on a word
  boundary with `…`; the book summary is no longer cut at 12 words, so keyword extraction from the summary and
  the cluster wiki now see the full summary. The `[library]` config section (`config.py` `LibraryConfig`) holds
  the summary limit, keyword store limit, primary keyword weight and shared-focus keyword count that were
  magic numbers in `library.py`. `tests/unit/test_library.py` covers the clip.
- Library recall passage (`library.py`, `PASSAGE_WORDS`): each `library_recall` hit gains a `passage`
  field, the FTS5 snippet of the note's body that matched the query. Rules a user writes into a
  Library note's L2 (for example a personal rule) were searchable but invisible in L0/L1 hits; this
  makes them visible in the recall payload. Additive field only; `tests/unit/test_library.py` covers it.

- Eager MCP tools (`adapters/setup.py` `_merge_json_mcp`, `_as_claude_entry`): for Claude Code the
  `agent-memory` entry is written with `"alwaysLoad": true`, so its tools load without a tool search.
  A rerun accepts an entry that already has it, one that lacks it (the key is added) and the
  `type: stdio` spelling `claude mcp add` writes. An entry with `alwaysLoad: false` or any other
  different value is still refused. Muse Code entries are unchanged. `tests/unit/test_host_setup.py`
  covers it.

- `packages/core/.../injection.py`: when `MEMORY.md` is longer than the injection budget, the
  cut Core index ends with one marker line, `[Core index truncated — use memory_recall to search
  older notes]`, before the Library catalog. An index within the budget is injected byte for byte,
  as before. `tests/unit/test_injection_truncation.py` and `test_write_triggers.py` cover it.

The CLI (`mem`), the hooks (`mem-hook`), the MCP server (`mem-mcp`) and every existing tool name
are unchanged.

## Documentation (2.0.0)

- `README.md` is replaced by a short local one; the user documentation is the repository's own `README.md`.
