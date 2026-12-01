---
name: book
description: Short command to ingest a book into the Second Brain Library. /book followed by a file path or words of its file name, optionally with a cluster or colour.
argument-hint: <path or file name words> [cluster or colour]
---

# /book

Book and options: `$ARGUMENTS` (if empty, ask which book).

Invoke the `book-to-network` skill with the Skill tool and follow it exactly. In short: you only dispatch. Never read the book or a batch file yourself. Run `book_extract.py extract`, read only `manifest.json`, then spawn fresh `book-worker` agents: one for Pass 1, one per batch for Pass 2, one for Pass 3.

Running `/book` again later in the same session is supported: each book gets its own work folder, and Pass 1 must always re-read `books/_clusters.json` from disk.

Words in the arguments that name a cluster or colour go, quoted, to the Pass 1 worker.
