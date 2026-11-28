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

The CLI (`mem`), the hooks (`mem-hook`), the MCP server (`mem-mcp`) and every tool name are
unchanged.
