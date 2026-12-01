#!/usr/bin/env python3
"""Install or remove Second Brain Lens on Windows, macOS and Linux.

    python scripts/setup.py install      engine, memory wiring, skill, starter notes, Lens button
    python scripts/setup.py uninstall    server, Lens button and skill; your notes stay

Standard library only. Run `python scripts/setup.py <command> --help` for the options.
Safe to run again: nothing is duplicated and no user file is overwritten.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "mod"))
import server as lens  # noqa: E402  (the server owns path discovery)

APP = lens.APP
PLUGIN_ID = f"{APP}@{APP}"
ENGINE = REPO / "engine"
VENV_BIN = ENGINE / ".venv" / ("Scripts" if lens.WINDOWS else "bin")
# No "Stop": it fires after every turn. A session is distilled when it ends or is compacted.
HOOK_EVENTS = ("SessionStart", "SessionEnd", "PreCompact")
LEGACY_SKILL = "agent-memory"
STARTER_DIR = REPO / "templates" / "vault-starter"
STARTER_GROUP = pathlib.Path("reference") / "second-brain"
STARTER_NOTES = ("wiki-index", "user", "soul", "wiki-log", "wiki-decision-log")

CLAUDE_HEADING = "# Long-term memory (Second Brain Lens)"
# Headings of earlier installs: a CLAUDE.md that has one keeps it, and --all removes the 1.x block.
OLD_HEADING = "# Long-term memory (Second Brain Lens / agent-memory)"
LEGACY_HEADING = "# Long-term memory (agent-memory)"
CLAUDE_BLOCK = f"""{CLAUDE_HEADING}

- Use the Second Brain Lens memory tools as the main long-term memory: `memory_recall`, then `memory_read` only as deep as needed, before a task that depends on earlier decisions or preferences.
- Record durable facts, decisions and preferences with `memory_record`. Fix wrong facts with `memory_correct`; use `memory_supersede` when a new fact replaces an old one.
- Follow the `second-brain-lens` skill for onboarding and for keeping `user`, `soul`, `wiki-index`, `wiki-log` and `wiki-decision-log` up to date.
- Do not put new long-term notes in `MEMORY.md`.
"""
OLD_BLOCK = CLAUDE_BLOCK.replace(CLAUDE_HEADING, OLD_HEADING).replace(
    "Use the Second Brain Lens memory tools as", "Use the `agent-memory` tools as")


class SetupError(Exception):
    pass


def say(text: str = "") -> None:
    print(text, flush=True)


def run(command: list, timeout: float = 600, check: bool = False, **options) -> subprocess.CompletedProcess:
    result = subprocess.run(
        [str(part) for part in command], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
        encoding="utf-8", errors="replace", **options,
    )
    if check and result.returncode:
        tail = (result.stderr or result.stdout).strip()[-1500:]
        raise SetupError(f"{' '.join(str(part) for part in command)} failed (exit {result.returncode}):\n{tail}")
    return result


def executable(name: str) -> pathlib.Path:
    return VENV_BIN / (f"{name}.exe" if lens.WINDOWS else name)


def same_path(left: str | pathlib.Path, right: str | pathlib.Path) -> bool:
    return os.path.normcase(os.path.abspath(str(left))) == os.path.normcase(os.path.abspath(str(right)))


class Backup:
    """Copies a file or folder aside, once, before the first change to it."""

    def __init__(self):
        self.root = lens.claude_dir() / "backups" / f"{APP}-{time.strftime('%Y%m%d-%H%M%S')}"
        self.saved: set[str] = set()

    def keep(self, path: pathlib.Path) -> None:
        if not path.exists() or str(path) in self.saved:
            return
        target = self.root / path.name
        number = 2
        while target.exists():
            target, number = self.root / f"{number}-{path.name}", number + 1
        self.root.mkdir(parents=True, exist_ok=True)
        if path.is_dir():
            shutil.copytree(path, target)
        else:
            shutil.copy2(path, target)
        self.saved.add(str(path))


def claude_state_file() -> pathlib.Path:
    return lens.config_files()[-1]


# ---------------------------------------------------------------- steps


def engine_works() -> bool:
    if not all(executable(name).is_file() for name in ("mem", "mem-hook", "mem-mcp")):
        return False
    try:
        return run([executable("mem"), "skill"], 60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def ensure_engine(reinstall: bool) -> None:
    if engine_works() and not reinstall:
        say(f"  ready: {lens.short(ENGINE / '.venv')}")
        return
    broken = executable("mem").is_file()
    uv = shutil.which("uv")
    if uv:
        command = [uv, "sync", "--all-packages"]
        if reinstall or broken:
            command.append("--reinstall")
        run(command, 900, check=True, cwd=ENGINE)
    else:
        if sys.version_info < (3, 12):
            raise SetupError("The engine needs Python 3.12+ or uv (https://docs.astral.sh/uv/).")
        python = executable("python")
        if not python.is_file() or broken:
            run([sys.executable, "-m", "venv", "--clear", ENGINE / ".venv"], 300, check=True)
        packages = []
        for name in ("core", "mcp", "executor", "adapters", "cli"):
            packages += ["-e", ENGINE / "packages" / name]
        run([python, "-m", "pip", "install", "--disable-pip-version-check", *packages], 900, check=True)
    if not engine_works():
        raise SetupError("The engine was installed but `mem` does not run. Run again with --reinstall.")
    say(f"  installed: {lens.short(ENGINE / '.venv')}")


SKILLS = (APP, "book-to-network", "book")
AGENTS = ("book-worker",)


def install_skill(backup: Backup) -> None:
    claude = lens.claude_dir()
    files = [(REPO / "skills" / name / "SKILL.md", claude / "skills" / name / "SKILL.md") for name in SKILLS]
    files += [(REPO / "agents" / f"{name}.md", claude / "agents" / f"{name}.md") for name in AGENTS]
    for source, target in files:
        if target.is_file() and target.read_bytes() == source.read_bytes():
            say(f"  up to date: {lens.short(target)}")
            continue
        # A skill folder is backed up whole; the agents folder is shared, so only the file.
        backup.keep(target.parent if target.name == "SKILL.md" else target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        say(f"  installed: {lens.short(target)}")


def remove_legacy_skill(backup: Backup) -> None:
    folder = lens.claude_dir() / "skills" / LEGACY_SKILL
    skill = folder / "SKILL.md"
    if not folder.exists():
        say("  no old memory skill")
        return
    text = skill.read_text(encoding="utf-8", errors="replace") if skill.is_file() else ""
    if f"name: {LEGACY_SKILL}" not in text or "mem recall" not in text:
        say(f"  left alone: {lens.short(folder)} does not look like the engine's skill")
        return
    backup.keep(folder)
    shutil.rmtree(folder)
    say(f"  removed the old skill (copy in {lens.short(backup.root)})")


def hooks_wired(store: pathlib.Path) -> bool:
    data = lens.read_json(lens.claude_dir() / "settings.json")
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        return False
    for event in HOOK_EVENTS:
        found = False
        for group in hooks.get(event) or []:
            for hook in group.get("hooks", []) if isinstance(group, dict) else []:
                tokens = lens.command_tokens(str(hook.get("command") or ""))
                if tokens and same_path(tokens[0], executable("mem-hook")) and "--store" in tokens[:-1]:
                    found = found or same_path(lens.expand(tokens[tokens.index("--store") + 1]), store)
        if not found:
            return False
    return True


def write_settings(path: pathlib.Path, data: dict) -> None:
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".settings-")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(json.dumps(data, indent=2) + "\n")
    os.replace(temp, path)


def remove_turn_end_hook(backup: Backup) -> None:
    """Earlier installs also hooked "Stop", which distilled after every turn. Other hooks stay."""
    settings = lens.claude_dir() / "settings.json"
    data = lens.read_json(settings)
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict) or not isinstance(hooks.get("Stop"), list):
        say("  no per-turn memory hook")
        return
    groups, changed = [], False
    for group in hooks["Stop"]:
        listed = group.get("hooks") if isinstance(group, dict) else None
        if not isinstance(listed, list):
            groups.append(group)
            continue
        kept = [hook for hook in listed if not is_memory_hook(hook)]
        changed = changed or len(kept) != len(listed)
        if kept:
            groups.append({**group, "hooks": kept})
    if not changed:
        say("  no per-turn memory hook")
        return
    if groups:
        hooks["Stop"] = groups
    else:
        del hooks["Stop"]
    backup.keep(settings)
    write_settings(settings, data)
    say("  removed the per-turn memory hook (Stop)")


def is_memory_hook(hook: object) -> bool:
    tokens = lens.command_tokens(str(hook.get("command") or "")) if isinstance(hook, dict) else []
    return bool(tokens) and pathlib.Path(tokens[0]).stem == "mem-hook" and "claude-code" in tokens


def mcp_entry() -> dict | None:
    for path in lens.config_files():
        data = lens.read_json(path)
        entry = ((data or {}).get("mcpServers") or {}).get("agent-memory") if isinstance(data, dict) else None
        if isinstance(entry, dict):
            return entry
    return None


def mcp_wired(store: pathlib.Path) -> bool:
    entry = mcp_entry()
    if not entry:
        return False
    value = (entry.get("env") or {}).get("AGENT_MEMORY_STORE")
    return bool(value) and same_path(entry.get("command") or "", executable("mem-mcp")) and same_path(lens.expand(value), store)


def load_memory_tools_eagerly(backup: Backup) -> None:
    """The memory and library tools load at session start. An `alwaysLoad` the user set stays."""
    path = claude_state_file()
    data = lens.read_json(path)
    entry = ((data or {}).get("mcpServers") or {}).get("agent-memory") if isinstance(data, dict) else None
    if not isinstance(entry, dict) or "alwaysLoad" in entry:
        return
    backup.keep(path)
    entry["alwaysLoad"] = True
    write_settings(path, data)
    say("  MCP tools set to load at session start (alwaysLoad)")


def wire_memory(store: pathlib.Path, live: bool, backup: Backup) -> None:
    """Hooks and MCP server, through the engine's own installer. Other hooks are kept."""
    if hooks_wired(store) and mcp_wired(store):
        say("  hooks and MCP server already point here")
        load_memory_tools_eagerly(backup)
        return
    claude = shutil.which("claude")
    if not claude:
        raise SetupError("The claude CLI is not on PATH. Install Claude Code first: https://docs.claude.com/claude-code")
    settings = lens.claude_dir() / "settings.json"
    backup.keep(settings)
    backup.keep(claude_state_file())
    command = [executable("mem"), "--store", store, "--json", "setup", "--host", "claude-code", "--settings", settings]
    if not live:
        command.append("--no-live")
    result = run(command, 900, env={**os.environ, "PYTHONUTF8": "1"})
    try:
        report = json.loads(result.stdout)
    except ValueError:
        raise SetupError("mem setup failed:\n" + (result.stderr or result.stdout).strip()[-1500:]) from None
    failed = [c for c in report.get("checks", []) if not c.get("ok") and c.get("required", True)]
    skipped = [c for c in failed if str(c.get("code", "")).endswith("LIVE_PREFLIGHT_SKIPPED")]
    for check in failed:
        if check not in skipped:
            say(f"  ! {check.get('code')}: {check.get('detail')}")
    if not hooks_wired(store):
        raise SetupError("The memory hooks were not registered. See the lines above.")
    # The claude CLI is the safe writer of its own config file, so it adds the MCP server.
    if not mcp_wired(store):
        if mcp_entry():
            raise SetupError(
                f"An agent-memory MCP entry for another folder exists in {lens.short(claude_state_file())}. "
                "Remove it with `claude mcp remove agent-memory --scope user` and run this again."
            )
        run([claude, "mcp", "add", "--scope", "user", "agent-memory", "--env", f"AGENT_MEMORY_STORE={store}",
             "--", executable("mem-mcp")], 120, check=True)
        if not mcp_wired(store):
            raise SetupError("The agent-memory MCP server was not registered.")
    # `claude mcp add` has no option for it, so the key goes into the entry it wrote.
    load_memory_tools_eagerly(backup)
    say("  hooks registered: " + ", ".join(HOOK_EVENTS))
    say("  MCP server registered: agent-memory")
    if skipped:
        say("  live reasoner check skipped (--no-live)")
    elif len(failed):
        say("  some checks failed; see the lines above")


def seed_notes(store: pathlib.Path) -> None:
    """Copy the starter notes the store lacks. A note with the same name anywhere counts."""
    mem = [executable("mem"), "--store", store]
    environment = {**os.environ, "PYTHONUTF8": "1"}
    if not (store / "config.toml").is_file():
        run([*mem, "init"], 120, check=True, env=environment)
    present = {path.stem for path in store.rglob("*.md")}
    missing = [name for name in STARTER_NOTES if name not in present]
    if not missing:
        say("  all starter notes exist; nothing copied")
        return
    folder = store / STARTER_GROUP
    folder.mkdir(parents=True, exist_ok=True)
    for name in missing:
        with open(folder / f"{name}.md", "xb") as out:  # never overwrites
            out.write((STARTER_DIR / f"{name}.md").read_bytes())
    run([*mem, "rebuild"], 180, check=True, env=environment)
    say(f"  copied to {lens.short(folder)}: {', '.join(missing)}")


def add_claude_block(backup: Backup) -> None:
    path = lens.claude_dir() / "CLAUDE.md"
    data = path.read_bytes() if path.is_file() else b""
    text = data.decode("utf-8-sig", "replace")
    if any(heading in text for heading in (CLAUDE_HEADING, OLD_HEADING, LEGACY_HEADING)):
        say("  the memory rules are already in CLAUDE.md")
        return
    backup.keep(path)
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    gap = newline * 2 if data.strip() else b""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((data.rstrip() if data.strip() else b"") + gap + CLAUDE_BLOCK.encode("utf-8").replace(b"\n", newline))
    say(f"  added to {lens.short(path)}")


def install_launcher(scope: str, backup: Backup) -> None:
    claude = shutil.which("claude")
    if not claude:
        raise SetupError("The claude CLI is not on PATH, so the Lens button cannot be installed.")
    plugins = lens.claude_dir() / "plugins"
    for path in (lens.claude_dir() / "settings.json", plugins / "installed_plugins.json", plugins / "known_marketplaces.json"):
        backup.keep(path)
    known = lens.read_json(plugins / "known_marketplaces.json") or {}
    location = (known.get(APP) or {}).get("installLocation")
    if location and not same_path(location, REPO / "mod"):
        run([claude, "plugin", "marketplace", "remove", APP], 120, check=True)
        location = None
    action = ["update", APP] if location else ["add", REPO / "mod"]
    run([claude, "plugin", "marketplace", *action], 300, check=True)
    run([claude, "plugin", "install", PLUGIN_ID, "--scope", scope], 300, check=True)
    run([claude, "plugin", "update", PLUGIN_ID, "--scope", scope], 300)  # picks up a newer version
    say("  Lens button installed (shows in new Claude Code sessions)")


def start_server() -> None:
    result = run([sys.executable, REPO / "mod" / "server.py", "--ensure", "--standalone"], 60)
    line = (result.stdout.strip().splitlines() or [""])[-1]
    if result.returncode:
        say(f"  ! {line or result.stderr.strip()[-500:]}")
    else:
        say(f"  running: {lens.URL}")


# ---------------------------------------------------------------- commands


def install(options: argparse.Namespace) -> int:
    backup = Backup()
    store = lens.expand(options.store).resolve() if options.store else lens.store_path().resolve()
    os.environ["AGENT_MEMORY_STORE"] = str(store)
    say(f"Second Brain Lens setup\nMemory store: {lens.short(store)}\n")
    steps = [
        ("Memory engine", lambda: ensure_engine(options.reinstall)),
        # The skill goes in first: the engine then leaves its own old skill out.
        ("Skill", lambda: install_skill(backup)),
        ("Per-turn hook", lambda: remove_turn_end_hook(backup)),
        ("Hooks and MCP server", lambda: wire_memory(store, not options.no_live, backup)),
        ("Old skill", lambda: remove_legacy_skill(backup)),
        ("Starter notes", lambda: seed_notes(store)),
        ("CLAUDE.md", lambda: add_claude_block(backup)),
    ]
    if not options.skip_launcher:
        steps.append(("Lens button", lambda: install_launcher(options.scope, backup)))
    if not options.no_start:
        steps.append(("Lens server", start_server))
    for number, (title, step) in enumerate(steps, 1):
        say(f"[{number}/{len(steps)}] {title}")
        step()
    if backup.saved:
        say(f"\nBackups of changed files: {lens.short(backup.root)}")
    say("\nDone. Check the memory engine with:")
    say(f'  "{executable("mem")}" doctor --host claude-code')
    say("Then start a new Claude Code session and press the Lens button under the chat box.")
    return 0


def remove_wiring(backup: Backup) -> None:
    """--all: take out this repo's hooks, its MCP entry and the CLAUDE.md block it wrote."""
    settings = lens.claude_dir() / "settings.json"
    data = lens.read_json(settings)
    if isinstance(data, dict) and isinstance(data.get("hooks"), dict):
        ours = os.path.normcase(str(executable("mem-hook"))).replace("\\", "/")
        changed = False
        for event, groups in list(data["hooks"].items()):
            if not isinstance(groups, list):
                continue
            kept = [g for g in groups if ours not in os.path.normcase(json.dumps(g)).replace("\\\\", "/").replace("\\", "/")]
            if kept != groups:
                changed = True
                if kept:
                    data["hooks"][event] = kept
                else:
                    del data["hooks"][event]
        if changed:
            backup.keep(settings)
            write_settings(settings, data)
            say("  removed the memory hooks")
    entry = mcp_entry()
    claude = shutil.which("claude")
    if entry and claude and same_path(entry.get("command") or "", executable("mem-mcp")):
        backup.keep(claude_state_file())
        run([claude, "mcp", "remove", "agent-memory", "--scope", "user"], 120)
        say("  removed the agent-memory MCP server")
    path = lens.claude_dir() / "CLAUDE.md"
    if path.is_file():
        data_bytes = path.read_bytes()
        for text, newline in itertools.product((CLAUDE_BLOCK, OLD_BLOCK), (b"\r\n", b"\n")):
            block = text.encode("utf-8").replace(b"\n", newline)
            if block in data_bytes:
                backup.keep(path)
                rest = data_bytes.replace(block, b"").rstrip()
                path.write_bytes(rest + newline if rest else b"")
                say("  removed the memory rules from CLAUDE.md")
                break


def uninstall(options: argparse.Namespace) -> int:
    backup = Backup()
    store = lens.store_path().resolve()
    if options.delete_memory and not options.yes:
        say(f"--delete-memory permanently deletes every note in {store}")
        try:
            answer = input("Type DELETE to confirm: ").strip() if sys.stdin.isatty() else ""
        except EOFError:
            answer = ""
        if answer != "DELETE":
            say("Nothing was changed.")
            return 1
    result = run([sys.executable, REPO / "mod" / "server.py", "--stop"], 60)
    say(result.stdout.strip() or "Could not stop the server.")
    claude = shutil.which("claude")
    if claude:
        for command in (["plugin", "uninstall", PLUGIN_ID], ["plugin", "marketplace", "remove", APP]):
            outcome = run([claude, *command], 300)
            say(f"  claude {' '.join(command)}: {'done' if not outcome.returncode else 'nothing to remove or failed'}")
    else:
        say("  ! The claude CLI is not on PATH, so the plugin entry was not removed.")
    shutil.rmtree(lens.claude_dir() / "plugins" / "cache" / APP, ignore_errors=True)
    try:
        (pathlib.Path(tempfile.gettempdir()) / f"{APP}.log").unlink(missing_ok=True)
    except OSError:
        say("  the server log is in use by another Lens server and was left in place")
    for name in SKILLS:
        skill = lens.claude_dir() / "skills" / name
        if skill.exists():
            backup.keep(skill)
            shutil.rmtree(skill)
            say(f"  removed the {name} skill")
    for name in AGENTS:
        agent = lens.claude_dir() / "agents" / f"{name}.md"
        if agent.is_file():
            backup.keep(agent)
            agent.unlink()
            say(f"  removed the {name} agent")
    if options.all or options.delete_memory:
        remove_wiring(backup)
    if options.delete_memory:
        if (store / "config.toml").is_file():
            shutil.rmtree(store)
            say(f"  deleted the memory store: {store}")
        else:
            say(f"  ! {store} does not look like a memory store; it was left alone")
    else:
        say(f"\nYour notes are untouched: {lens.short(store)}")
    if not (options.all or options.delete_memory):
        say("The memory hooks and MCP server stay active. Use --all to remove them too.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install or remove Second Brain Lens.")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("install", help="install or repair everything")
    add.add_argument("--store", help="memory store folder (default: the configured one, else ~/agent-memory-store)")
    add.add_argument("--scope", choices=("user", "project", "local"), default="user", help="plugin scope")
    add.add_argument("--no-live", action="store_true", help="skip the engine's live reasoner check (uses no model tokens)")
    add.add_argument("--reinstall", action="store_true", help="rebuild the engine environment")
    add.add_argument("--skip-launcher", action="store_true", help="do not install the Lens button")
    add.add_argument("--no-start", action="store_true", help="do not start the Lens server")
    add.set_defaults(handler=install)
    remove = commands.add_parser("uninstall", help="remove the server, button and skill")
    remove.add_argument("--all", action="store_true", help="also remove the memory hooks, MCP server and CLAUDE.md rules")
    remove.add_argument("--delete-memory", action="store_true", help="also delete the memory store (implies --all)")
    remove.add_argument("--yes", action="store_true", help="do not ask before --delete-memory")
    remove.set_defaults(handler=uninstall)
    options = parser.parse_args(argv)
    try:
        return options.handler(options)
    except (SetupError, OSError, subprocess.SubprocessError, lens.ApiError) as error:
        say(f"\nSetup stopped: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
