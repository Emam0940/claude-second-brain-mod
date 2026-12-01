# Memory engine

The local memory engine of Second Brain Lens: plain Markdown notes as the source of truth, a SQLite
index beside them that can be rebuilt at any time, hooks, an MCP server and the `mem` command.

It is vendored third-party code. Attribution and licence: [`../NOTICE.md`](../NOTICE.md) and [`LICENSE`](LICENSE).
Local changes are listed in [`VENDORED.md`](VENDORED.md); rules for changing the code are in [`CLAUDE.md`](CLAUDE.md).

```bash
uv sync --all-packages
uv run pytest
```
