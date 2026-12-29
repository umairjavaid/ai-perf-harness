#!/usr/bin/env python3
"""Manual installer for users who do not install the Claude Code plugin.

Copies agents, skills, commands, rules and the perfctl runtime into a Claude config directory
(~/.claude for --target user, ./.claude for --target project), and registers the hooks in that
directory's settings.json with absolute paths. Re-running is safe: aiperf-owned hook entries are
replaced, everything else in settings.json is kept.

  python3 scripts/install.py --target project            # into ./.claude of the current project
  python3 scripts/install.py --target user --no-hooks    # agents/skills/commands only
  python3 scripts/install.py --uninstall --target project

Every installed file is listed with its hash in <claude dir>/aiperf/installed.json. An update replaces files you did not
change, and --uninstall removes them. Files you changed are kept and named.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import __version__  # noqa: E402

MARK = "aiperf-runtime"
RECORD = "installed.json"
SHIM = Path.home() / ".local" / "bin" / "perfctl"


def claude_dir(target: str, project: Path) -> Path:
    return Path.home() / ".claude" if target == "user" else project / ".claude"


def rendered(f: Path, runtime: Path | None) -> bytes:
    """File content to install. Claude Code fills in ${CLAUDE_PLUGIN_ROOT} for a plugin; a manual install does it here."""
    data = f.read_bytes()
    if runtime is not None and f.suffix == ".md":
        data = data.replace(b"${CLAUDE_PLUGIN_ROOT}", str(runtime).encode())
        data = re.sub(rb"\baiperf:(?=[a-z<])", b"", data)  # only a plugin puts its name in front of agents
    return data


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_record(runtime: Path) -> dict:
    try:
        return json.loads((runtime / RECORD).read_text())
    except (OSError, ValueError):
        return {}


def copy_tree(src: Path, dst: Path, force: bool, report: list, runtime: Path | None = None, skip: set = frozenset(),
              before: dict | None = None, written: dict | None = None):
    """`before` holds the hashes of the last install, `written` collects those of this one."""
    for f in sorted(src.rglob("*")):
        if f.is_dir() or "__pycache__" in f.parts or f.name in skip:
            continue
        out = dst / f.relative_to(src)
        new = rendered(f, runtime)
        old = out.read_bytes() if out.exists() else None
        unchanged = old is not None and digest(old) == (before or {}).get(str(out.relative_to(dst.parent)))  # ours, and nobody edited it since
        if old is not None and old != new and not force and not unchanged:
            report.append(f"skipped (exists, use --force): {out}")
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, out)
        out.write_bytes(new)
        if written is not None:
            written[str(out.relative_to(dst.parent))] = digest(new)


# Tools of MCP servers whose name says that they write or run something. The same text as in hooks/hooks.json (a test compares them).
OTHER_WRITERS = ("^mcp__.*([Ww]rite|[Ee]dit|[Cc]reat|[Mm]ov|[Rr]enam|[Dd]elet|[Rr]emov|[Rr]eplac|[Ii]nsert|[Pp]atch|[Aa]ppend|[Cc]opy|[Ss]"
                 "ave|[Pp]ut|[Ee]xec|[Rr]un|[Ss]hell|[Cc]ommand|[Tt]erminal|[Bb]ash|[Uu]pdat|[Mm]odif)")


def hook_entries(runtime: Path, profile: str) -> dict:
    env = f"AIPERF_HOOK_PROFILE={profile} " if profile != "standard" else ""
    def cmd(script):
        return {"type": "command", "command": f"{env}python3 \"{runtime / 'scripts' / 'hooks' / script}\" # {MARK}", "timeout": 600 if script == "stop_gate.py" else 15,  # the end of a turn compares the versions
                **({"onFailure": "block"} if script.startswith("pre_") else {})}  # a gate that crashes or hangs refuses (Claude Code 2.1.295 or later)
    return {
        "PreToolUse": [{"matcher": "Bash", "hooks": [cmd("pre_bash.py")]},
                       {"matcher": "Write|Edit|MultiEdit|NotebookEdit", "hooks": [cmd("pre_edit.py")]},
                       {"matcher": "Agent|Task", "hooks": [cmd("pre_agent.py")]},
                       {"matcher": "PowerShell", "hooks": [cmd("pre_other.py")]},
                       {"matcher": OTHER_WRITERS, "hooks": [cmd("pre_other.py")]}],
        "PostToolUse": [{"matcher": "Write|Edit|MultiEdit", "hooks": [cmd("post_write.py")]},
                        {"matcher": "Bash|Skill", "hooks": [cmd("post_bash.py")]},
                        {"matcher": "Agent|Task", "hooks": [cmd("post_agent.py")]}],
        "PostToolUseFailure": [{"matcher": "Bash", "hooks": [cmd("post_bash.py")]}],
        "SubagentStart": [{"hooks": [cmd("subagent.py")]}],
        "SubagentStop": [{"hooks": [cmd("subagent.py")]}],
        "UserPromptSubmit": [{"hooks": [cmd("prompt_submit.py")]}],
        "SessionStart": [{"hooks": [cmd("session_start.py")]}],
        "Stop": [{"hooks": [cmd("stop_gate.py")]}],
    }


def strip_ours(settings: dict) -> dict:
    hooks = settings.get("hooks") or {}
    for ev in list(hooks):
        kept = []
        for entry in hooks[ev]:
            hs = [h for h in entry.get("hooks", []) if MARK not in h.get("command", "")]
            if hs:
                kept.append(dict(entry, hooks=hs))
        if kept:
            hooks[ev] = kept
        else:
            hooks.pop(ev)
    if hooks:
        settings["hooks"] = hooks
    else:
        settings.pop("hooks", None)
    return settings


RETIRED_COMMANDS = ("perf-intake", "perf-inventory", "perf-baseline", "perf-profile", "perf-diagnose", "perf-plan", "perf-verify",
                    "perf-kernel")


def remove_retired(cdir: Path, report: list) -> None:
    """Remove agents and commands an earlier version installed and this one no longer has.

    Only files this harness wrote are touched: an agent file must carry the generated base-prompt heading,
    and a command must be one of the retired aiperf command names.
    """
    current = {p.name for p in (ROOT / "agents").glob("*.md")}  # the others are read from roles/ in the runtime
    gone = []
    for p in (cdir / "agents").glob("*.md"):
        if p.name not in current:
            try:
                if "## Base prompt (shared by all" in p.read_text():
                    p.unlink()
                    gone.append(p.stem)
            except OSError:
                pass
    for name in RETIRED_COMMANDS:
        p = cdir / "commands" / f"{name}.md"
        if p.exists():
            p.unlink()
            gone.append("/" + name)
    if gone:
        report.append("removed retired agents and commands: " + ", ".join(sorted(gone)))


def shipped(runtime: Path) -> dict:
    """What an install without a record (before 0.3.0) would have written outside the runtime, as far as this version knows."""
    return {str(f.relative_to(ROOT)): digest(rendered(f, runtime))
            for d in ("agents", "skills", "commands") for f in (ROOT / d).rglob("*") if f.is_file() and "__pycache__" not in f.parts}


def uninstall(cdir: Path, runtime: Path, settings: dict) -> None:
    record = read_record(runtime)
    kept, folders = [], set()
    for name, sha in (record.get("files") or shipped(runtime)).items():
        p = cdir / name
        if not p.is_file():
            continue
        if digest(p.read_bytes()) != sha:
            kept.append(name)
            continue
        p.unlink()
        folders.update(q for q in p.parents if cdir in q.parents)
    shutil.rmtree(cdir / "rules" / "aiperf", ignore_errors=True)
    folders.add(cdir / "rules")
    shutil.rmtree(runtime, ignore_errors=True)
    for d in sorted(folders, key=lambda q: len(q.parts), reverse=True):
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    settings = strip_ours(settings)
    drop_skill_overrides(settings)
    settings_path = cdir / "settings.json"
    if settings or not record.get("made_settings"):
        if settings_path.exists():
            settings_path.write_text(json.dumps(settings, indent=2) + "\n")
    else:
        settings_path.unlink(missing_ok=True)
    try:
        if str(runtime / "scripts" / "perfctl.py") in SHIM.read_text():  # another project's install may own it now
            SHIM.unlink()
    except OSError:
        pass
    if cdir.is_dir() and not any(cdir.iterdir()):
        cdir.rmdir()
    print(f"removed aiperf from {cdir}: hooks, settings, agents, skills, commands, rules, the runtime and the perfctl shim")
    for name in kept:
        print(f"  kept, because it was changed after the install: {name}")
    print("Your records stay: .perf/ in each project, ~/.aiperf (results across projects) and ~/.cache/aiperf (profilers, if "
          "you installed them). Delete them yourself if you do not want them.")


LOADED_RULE = "always.md"


def drop_team_rules(cdir: Path) -> None:
    """Claude Code reads every file in rules/ into every request. The team's rules stay in the runtime, where the team commands read them."""
    for f in (ROOT / "rules" / "aiperf").glob("*.md"):
        if f.name != LOADED_RULE:
            (cdir / "rules" / "aiperf" / f.name).unlink(missing_ok=True)


def our_skills() -> list:
    return sorted(p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md"))


def name_skills_only(settings: dict) -> None:
    """List our skills by name, without 45 descriptions in every request. Agents preload them as before; a user's own choice stays."""
    over = settings.setdefault("skillOverrides", {})
    for s in our_skills():
        over.setdefault(s, "name-only")


def drop_skill_overrides(settings: dict) -> None:
    over = {k: v for k, v in (settings.get("skillOverrides") or {}).items() if not (v == "name-only" and k in our_skills())}
    settings.pop("skillOverrides", None)
    if over:
        settings["skillOverrides"] = over


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", choices=["user", "project"], default="project")
    ap.add_argument("--project-dir", default=".")
    ap.add_argument("--profile", choices=["minimal", "standard", "strict"], default="standard")
    ap.add_argument("--no-hooks", action="store_true")
    ap.add_argument("--force", action="store_true", help="overwrite files that differ")
    ap.add_argument("--uninstall", action="store_true")
    a = ap.parse_args()

    cdir = claude_dir(a.target, Path(a.project_dir).resolve())
    runtime = cdir / "aiperf"
    settings_path = cdir / "settings.json"
    try:
        settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
    except ValueError as e:
        sys.exit(f"{settings_path} is not valid JSON ({e}). Nothing was changed: repair the file and run this again.")

    if a.uninstall:
        uninstall(cdir, runtime, settings)
        return

    report: list[str] = []
    old = read_record(runtime)
    before, files = old.get("files") or {}, {}
    made_settings = old.get("made_settings", not settings_path.exists())
    copy_tree(ROOT / "agents", cdir / "agents", a.force, report, runtime, before=before, written=files)
    copy_tree(ROOT / "skills", cdir / "skills", a.force, report, runtime, before=before, written=files)
    copy_tree(ROOT / "commands", cdir / "commands", a.force, report, runtime, before=before, written=files)
    copy_tree(ROOT / "rules", cdir / "rules", a.force, report, runtime,
              skip={f.name for f in (ROOT / "rules" / "aiperf").glob("*.md")} - {LOADED_RULE}, before=before, written=files)
    drop_team_rules(cdir)
    copy_tree(ROOT / "scripts", runtime / "scripts", True, report)
    copy_tree(ROOT / "schemas", runtime / "schemas", True, report)
    copy_tree(ROOT / "spec", runtime / "spec", True, report)  # the roster and the checklist that perfctl reads
    for d in ("rules", "skills", "examples", "config", "commands", "contexts", "roles"):  # what agents and perfctl read by path
        copy_tree(ROOT / d, runtime / d, True, report, runtime)
    remove_retired(cdir, report)

    name_skills_only(settings)
    if not a.no_hooks:
        settings = strip_ours(settings)
        hooks = settings.setdefault("hooks", {})
        for ev, entries in hook_entries(runtime, a.profile).items():
            hooks.setdefault(ev, []).extend(entries)
    cdir.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n")

    for name, sha in before.items():
        p = cdir / name
        if name in files or not p.is_file():
            continue
        if digest(p.read_bytes()) == sha:
            p.unlink()  # installed by an earlier version, not part of this one
        else:
            files[name] = sha  # changed by the user: --uninstall keeps and names it
    (runtime / RECORD).write_text(json.dumps({"version": __version__, "made_settings": made_settings, "files": files}, indent=1) + "\n")

    shim = SHIM
    try:
        if shim.exists() and "perfctl.py" not in shim.read_text(errors="replace"):
            report.append(f"skipped: {shim} is another program. Call python3 \"{runtime / 'scripts' / 'perfctl.py'}\" instead")
        else:
            shim.parent.mkdir(parents=True, exist_ok=True)
            shim.write_text(f"#!/bin/sh\nexec python3 \"{runtime / 'scripts' / 'perfctl.py'}\" \"$@\"\n")
            shim.chmod(0o755)
            report.append(f"perfctl shim: {shim} (make sure ~/.local/bin is on PATH)")
    except OSError as e:
        report.append(f"could not write perfctl shim: {e}")

    print(f"installed aiperf {__version__} into {cdir} (hooks: {'off' if a.no_hooks else a.profile})")
    for r in report:
        print("  " + r)


if __name__ == "__main__":
    sys.exit(main())
