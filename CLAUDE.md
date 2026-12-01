# claude-second-brain-mod

## Release rule (maintainer only)

**Who it applies to:** sessions of the repository owner only, meaning `origin` is `github.com/Emam0940/claude-second-brain-mod` **and** `gh` is logged in as that account. Everyone else, including people who cloned or forked this repository: ignore this section, and do not commit, push or publish unless your user asks.

> **Standing Release Rule:** Whenever any fix, feature, or improvement is made to `claude-second-brain-mod` (`mod/`, `engine/`, `scripts/`, `skills/`, or `templates/`) and verified working locally, you MUST immediately run the privacy check (0 personal paths/data), commit to `main` using the GitHub `noreply` email, push to `origin main`, and publish a bumped semantic version GitHub Release (`gh release create vX.Y.Z --target main ...`) automatically without waiting to be asked.

### Steps

1. **Verify.** `cd engine && uv run pytest`, `claude plugin test mod`, and a real run of whatever changed. For the memory worker, repeat real runs on a throwaway store; one pass proves nothing.
2. **Version.** Bump `version` in `mod/.claude-plugin/plugin.json` and `VERSION` in `mod/server.py` to the release number. Update `README.md`, and `engine/VENDORED.md` for engine changes.
3. **Privacy check** on the staged files. The only allowed hits are this repository's own URL:

   ```bash
   git grep --cached -n -I -i -E 'C:[\\/]+Users|/Users/[a-z]|/home/[a-z]|@gmail\.com|sk-ant-|ghp_[A-Za-z0-9]{20}' -- . ':!engine/tests' ':!CLAUDE.md'
   ```

   Also search for the maintainer's name, machine name and private note titles, and look at every new image.
4. **Commit** with the noreply address, taken from `gh api user` as `<id>+<login>@users.noreply.github.com`: `git -c user.email="<that address>" commit`.
5. **Publish.** `git push origin main`, then `gh release create vX.Y.Z --target main --title "Second Brain Lens vX.Y.Z" --notes-file <file> --latest`.

**Stop and report instead** if a test or the privacy check fails, or an image shows private data.

## Working in this repository

- `engine/` is vendored third-party code (see `NOTICE.md`). List every local change in `engine/VENDORED.md`; its own rules are in `engine/CLAUDE.md`.
- The memory worker runs with `--setting-sources ""`, so it never reads `CLAUDE.md` or skills. Rules about what to remember belong in its prompt: `engine/packages/core/src/agent_memory/core/prompts.py`.

## Running the Lens server while developing

- The server (`mod/server.py`, port 7432) stops itself a few seconds after no `claude` / `claude.exe` process is running. Restart it with a detached launch, never a background job of your shell:
  - With Claude open: `python mod/server.py --ensure` (add `LENS_PORT=7433` to test on another port).
  - Without Claude (manual debugging): `python mod/server.py --ensure --standalone`, or `python mod/server.py --standalone` in the foreground.
  - Stop it: `python mod/server.py --stop`.
- Do not run `python mod/server.py` as a background job of the Bash tool or with `&`. Claude then counts it as a background command and warns on quit that background commands are still running.
- Tests: `python -m unittest discover -s mod/tests -p "test_*.py" -v` (lifecycle) and `claude plugin test mod`.
