#!/usr/bin/env python3
"""Manual installer for users who do not install the Claude Code plugin.

Copies agents, skills, commands, rules and the perfctl runtime into a Claude config directory
(~/.claude for --target user, ./.claude for --target project), and registers the hooks in that
directory's settings.json with absolute paths. Re-running is safe: aiperf-owned hook entries are
replaced, everything else in settings.json is kept.

  python3 scripts/install.py --target project            # into ./.claude of the current project
  python3 scripts/install.py --target user --no-hooks    # agents/skills/commands only
  python3 scripts/install.py --uninstall --target project
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARK = "aiperf-runtime"


def claude_dir(target: str, project: Path) -> Path:
    return Path.home() / ".claude" if target == "user" else project / ".claude"


def rendered(f: Path, runtime: Path | None) -> bytes:
    """File content to install. Claude Code fills in ${CLAUDE_PLUGIN_ROOT} for a plugin; a manual install does it here."""
    data = f.read_bytes()
    if runtime is not None and f.suffix == ".md":
        data = data.replace(b"${CLAUDE_PLUGIN_ROOT}", str(runtime).encode())
        data = re.sub(rb"\baiperf:(?=[a-z<])", b"", data)  # only a plugin puts its name in front of agents
    return data


def copy_tree(src: Path, dst: Path, force: bool, report: list, runtime: Path | None = None, skip: set = frozenset()):
    for f in sorted(src.rglob("*")):
        if f.is_dir() or "__pycache__" in f.parts or f.name in skip:
            continue
        out = dst / f.relative_to(src)
        if out.exists() and not force and out.read_bytes() != rendered(f, runtime):
            report.append(f"skipped (exists, use --force): {out}")
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, out)
        out.write_bytes(rendered(f, runtime))


# Tools of MCP servers whose name says that they write or run something. The same text as in hooks/hooks.json (a test compares them).
OTHER_WRITERS = ("^mcp__.*([Ww]rite|[Ee]dit|[Cc]reat|[Mm]ov|[Rr]enam|[Dd]elet|[Rr]emov|[Rr]eplac|[Ii]nsert|[Pp]atch|[Aa]ppend|[Cc]opy|[Ss]"
                 "ave|[Pp]ut|[Ee]xec|[Rr]un|[Ss]hell|[Cc]ommand|[Tt]erminal|[Bb]ash|[Uu]pdat|[Mm]odif)")


def hook_entries(runtime: Path, profile: str) -> dict:
    env = f"AIPERF_HOOK_PROFILE={profile} " if profile != "standard" else ""
    def cmd(script):
        return {"type": "command", "command": f"{env}python3 \"{runtime / 'scripts' / 'hooks' / script}\" # {MARK}", "timeout": 15,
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
    current = {p.name for p in (ROOT / "agents").glob("*.md")}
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
    settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}

    if a.uninstall:
        settings = strip_ours(settings)
        drop_skill_overrides(settings)
        settings_path.write_text(json.dumps(settings, indent=2) + "\n")
        shutil.rmtree(runtime, ignore_errors=True)
        shutil.rmtree(cdir / "rules" / "aiperf", ignore_errors=True)
        print(f"removed aiperf hooks and runtime from {cdir}. Agents, skills and commands were left in place; "
              "delete them by name if you want (the list: rules/aiperf/agents.md in the harness repository).")
        return

    report: list[str] = []
    copy_tree(ROOT / "agents", cdir / "agents", a.force, report, runtime)
    copy_tree(ROOT / "skills", cdir / "skills", a.force, report, runtime)
    copy_tree(ROOT / "commands", cdir / "commands", a.force, report, runtime)
    copy_tree(ROOT / "rules", cdir / "rules", a.force, report, runtime,
              skip={f.name for f in (ROOT / "rules" / "aiperf").glob("*.md")} - {LOADED_RULE})
    drop_team_rules(cdir)
    copy_tree(ROOT / "scripts", runtime / "scripts", True, report)
    copy_tree(ROOT / "schemas", runtime / "schemas", True, report)
    copy_tree(ROOT / "spec", runtime / "spec", True, report)  # the roster and the checklist that perfctl reads
    for d in ("rules", "skills", "examples", "config", "commands"):  # what agents and perfctl read by path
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

    shim = Path.home() / ".local" / "bin" / "perfctl"
    try:
        shim.parent.mkdir(parents=True, exist_ok=True)
        shim.write_text(f"#!/bin/sh\nexec python3 \"{runtime / 'scripts' / 'perfctl.py'}\" \"$@\"\n")
        shim.chmod(0o755)
        report.append(f"perfctl shim: {shim} (make sure ~/.local/bin is on PATH)")
    except OSError as e:
        report.append(f"could not write perfctl shim: {e}")

    print(f"installed aiperf into {cdir} (hooks: {'off' if a.no_hooks else a.profile})")
    for r in report:
        print("  " + r)


if __name__ == "__main__":
    sys.exit(main())
