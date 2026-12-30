#!/usr/bin/env python3
"""Install AIPERF project-local instructions and roles for Codex or Cursor."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ".aiperf/clients.json"
BEGIN = "<!-- aiperf:begin -->"
END = "<!-- aiperf:end -->"
BLOCK = f"""{BEGIN}
## AIPERF performance work

For AI performance tasks, use the aiperf-perf skill. The shared engine is
`python3 .aiperf/runtime/scripts/perfctl.py` from the project root.

Never run `confirm-slo`, `approve`, `sandbox`, `pause`, `resume` or
`allow-live-load`: they record a decision of the user, so give the user the
command. The same holds for sudo, drivers and changes to a live system. Run
model servers, training and other heavy jobs only through perfctl
(`perfctl guard --help`). Hooks refuse these when the user has allowed the
project's hooks; the rules hold also without them.
{END}"""

# The file in which each client reads a project's hooks, and what goes into it.
HOOKS = {"codex": ".codex/hooks.json", "cursor": ".cursor/hooks.json"}
GATE = "scripts/clients/pre_client.py"
LIMIT = 90  # seconds. After this limit both clients let the call through, so it is longer than all that pre_client.py waits for
TEAM_ONLY = {"perf-method-loop", "experiment-contract", "verification-verdict", "stop-and-anti-loop", "team-handoff"}  # the full-team method, which needs Claude Code


def digest(data):
    return hashlib.sha256(data).hexdigest()


def frontmatter(text):
    match = re.match(r"\A---\n(.*?)\n---\n(.*)\Z", text, re.S)
    if not match:
        raise ValueError("missing Markdown front matter")
    fields = {}
    for line in match[1].splitlines():
        key, sep, value = line.partition(":")
        if sep and not line.startswith(" "):
            fields[key.strip()] = value.strip()
    return fields, match[2]


def hook_command(client):
    """Find the project's copy from the folder the client works in. Every failure ends in 2, the one exit code that refuses in both clients."""
    gate = f".aiperf/runtime/{GATE}"
    return (f'd="$PWD"; while [ "$d" != / ] && [ ! -f "$d/{gate}" ]; do d="$(dirname "$d")"; done; '
            f'[ -f "$d/{gate}" ] || {{ echo "aiperf: the safety check is missing here: run install_client.py again, or with --uninstall" >&2; exit 2; }}; '
            f'python3 "$d/{gate}" {client} || exit 2')


def hook_entries(client):
    command = {"command": hook_command(client), "timeout": LIMIT}
    if client == "codex":
        return {"PreToolUse": [{"matcher": "^(Bash|apply_patch|mcp__.*)$", "hooks": [{"type": "command", **command}]}]}
    return {"beforeShellExecution": [command], "beforeMCPExecution": [command], "preToolUse": [{"matcher": "Write|Delete", **command}]}


def with_hooks(text, client, add):
    """The client's hooks file with our entries put in or taken out. The user's own entries stay."""
    try:
        doc = json.loads(text) if text.strip() else {}
    except ValueError as e:
        raise ValueError(f"{HOOKS[client]} is not valid JSON ({e}); repair or move it first") from None
    hooks = doc.get("hooks", {}) if isinstance(doc, dict) else None
    if not isinstance(hooks, dict) or not all(isinstance(v, list) and all(isinstance(e, dict) for e in v) for v in hooks.values()):
        raise ValueError(f"{HOOKS[client]} does not look like a hooks file; repair or move it first")
    kept = {}
    for event, entries in hooks.items():
        rows = []
        for e in entries:
            if GATE in str(e.get("command", "")):
                continue
            if isinstance(e.get("hooks"), list):
                inner = [h for h in e["hooks"] if not (isinstance(h, dict) and GATE in str(h.get("command", "")))]
                if not inner and e["hooks"]:
                    continue
                e = {**e, "hooks": inner}
            rows.append(e)
        if rows or not entries:
            kept[event] = rows
    if add:
        for event, entries in hook_entries(client).items():
            kept[event] = [*kept.get(event, []), *entries]
        if client == "cursor":
            doc.setdefault("version", 1)
    return {**doc, "hooks": kept}


def portable(body):
    return body.replace("${CLAUDE_PLUGIN_ROOT}", ".aiperf/runtime").replace("aiperf:", "aiperf_")


def plan(clients):
    files = {}
    for folder in ("scripts/aiperf", "scripts/hooks", "scripts/clients", "spec", "schemas", "skills", "agents", "roles", "examples", "config", "commands", "rules", "contexts", "docs"):
        for src in sorted((ROOT / folder).rglob("*")):
            if src.is_file() and "__pycache__" not in src.parts and src.suffix != ".pyc":
                data = src.read_bytes()
                if src.suffix == ".md":  # Claude Code fills this in for a plugin; perfctl prints these files as they are
                    data = data.replace(b"${CLAUDE_PLUGIN_ROOT}", b".aiperf/runtime")
                files[".aiperf/runtime/" + src.relative_to(ROOT).as_posix()] = data
    files[".aiperf/runtime/scripts/perfctl.py"] = (ROOT / "scripts/perfctl.py").read_bytes()
    for src in sorted((ROOT / "skills").glob("*/SKILL.md")):
        if src.parent.name in TEAM_ONLY:
            continue
        fields, body = frontmatter(src.read_text())
        name = "aiperf-" + src.parent.name
        desc = fields["description"]
        header = f"---\nname: {name}\ndescription: {json.dumps(desc, ensure_ascii=False)}\n---\n"
        note = "\nPaths in this playbook are relative to .aiperf/runtime unless they refer to the user's project. Use the aiperf-perf skill for client workflow instructions.\n\n"
        files[f".agents/skills/{name}/SKILL.md"] = (header + note + portable(body)).encode()
    entry = """---
name: aiperf-perf
description: Measure and improve AI training or inference performance using AIPERF.
---

# AIPERF performance mission

`perfctl` below means `python3 .aiperf/runtime/scripts/perfctl.py`, run from the
project root.

1. Run `perfctl how` and follow the steps it prints: that is the light route, the
   one route this integration supports. One agent works, perfctl times each
   version, compares its answer with the original's and keeps the record.
   `perfctl <command> --help` shows the options.
2. Give the user the `confirm-slo` line that `perfctl start` prints. Never run it
   yourself, alone or in a chain: it says that a person confirmed the goal. They
   run it in a terminal of their own.
3. `perfctl scenario` lists guides to causes and fixes. The `aiperf-*` skills hold
   more on one subject.
4. Where perfctl names a specialist (`aiperf:specialist` and an agent name such as
   `diagnosis`), start the subagent `aiperf_specialist` in Codex or
   `aiperf-specialist` in Cursor and begin its prompt with that name. Without
   subagents, run `perfctl agent <name>` and take that view yourself. It advises;
   you make the change and measure it.

The team routes (contracts, verdicts, `/perf-mission`, `/perf-team`) need records
that only the Claude Code hooks write. If a job needs them, say so.
"""
    files[".agents/skills/aiperf-perf/SKILL.md"] = entry.encode()
    if "cursor" in clients:
        files[".cursor/rules/aiperf.mdc"] = b"""---
description: Use AIPERF for AI performance engineering tasks
alwaysApply: false
---

For AI performance work, read the aiperf-perf skill in
.agents/skills/aiperf-perf/SKILL.md. Use the shared perfctl engine and
the relevant AIPERF specialist role when needed.
"""
        files[".cursor/commands/perf.md"] = b"""Use the aiperf-perf skill in .agents/skills/aiperf-perf/SKILL.md.
Apply it to the performance goal in the user's message.
"""
    for src in sorted((ROOT / "agents").glob("*.md")):
        fields, body = frontmatter(src.read_text())
        role, desc = src.stem, fields.get("description", src.stem)  # one file: it asks perfctl for the role that its prompt names
        instructions = ("You are an AIPERF specialist. Work on the bounded task supplied by the parent. "
                        "Read project paths relative to the project root. The shared runtime is .aiperf/runtime. "
                        "Return findings and evidence to the parent. Use native client tools. "
                        "Treat Claude-specific tool names in the playbook as conceptual roles.\n\n" + portable(body))
        if "codex" in clients:
            name = "aiperf_" + role.replace("-", "_")
            content = (f"name = {json.dumps(name)}\ndescription = {json.dumps(desc, ensure_ascii=False)}\n"
                       f"developer_instructions = {json.dumps(instructions, ensure_ascii=False)}\n")
            files[f".codex/agents/{name}.toml"] = content.encode()
        if "cursor" in clients:
            name = "aiperf-" + role
            content = (f"---\nname: {name}\ndescription: {json.dumps(desc, ensure_ascii=False)}\n---\n\n"
                       + instructions.replace("aiperf_", "aiperf-"))
            files[f".cursor/agents/{name}.md"] = content.encode()
    return files


def strip_block(text):
    if BEGIN not in text and END not in text:
        return text
    if text.count(BEGIN) != 1 or text.count(END) != 1 or text.index(BEGIN) > text.index(END):
        raise ValueError("malformed AIPERF block in AGENTS.md")
    start, end = text.index(BEGIN), text.index(END) + len(END)
    return text[:start] + text[end:]


def put(path, data):
    """Write a file whole or not at all: a full disk or a stop in between leaves the old one."""
    path = path.resolve()  # AGENTS.md may be a link
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".aiperf-new")
    try:
        new.write_bytes(data)
        if path.exists():
            shutil.copymode(path, new)
        os.replace(new, path)
    finally:
        new.unlink(missing_ok=True)


def as_json(doc):
    return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode()


def update(project, client, uninstall=False):
    project = project.resolve()
    if not project.is_dir():
        raise ValueError("project directory must already exist")
    state_path = project / STATE
    state = json.loads(state_path.read_text()) if state_path.exists() else {"clients": [], "files": {}}
    # An install that was cut short left the clients and files it was going to write, so this run can go on from there.
    clients = set(state["clients"]) | set(state.get("writing", {}).get("clients", []))
    requested = {"codex", "cursor"} if client == "both" else {client}
    clients = clients - requested if uninstall else clients | requested
    desired = plan(clients) if clients else {}
    previous = {rel: {sha} for rel, sha in state["files"].items()}
    for rel, sha in state.get("writing", {}).get("files", {}).items():
        previous.setdefault(rel, set()).add(sha)
    warnings = []
    for rel, ours in previous.items():
        p = project / rel
        if p.exists() and digest(p.read_bytes()) not in ours:
            if not uninstall:
                raise ValueError(f"modified installed file: {rel}; preserve or move it before updating")
            warnings.append(f"kept modified file {rel}")
            desired.pop(rel, None)
    for rel, data in desired.items():
        p = project / rel
        if p.exists() and rel not in previous:
            raise ValueError(f"existing file differs: {rel}; move it before installing")
    agents = project / "AGENTS.md"
    agents_created = state.get("agents_created", not agents.exists())
    text = agents.read_text() if agents.exists() else ""
    if not state_path.exists() and (BEGIN in text or END in text):
        raise ValueError("untracked AIPERF block in AGENTS.md; resolve it before installing")
    cleaned = strip_block(text)
    hooks_created = dict(state.get("hooks_created", {}))
    hooks = {}
    for name, rel in HOOKS.items():
        p = project / rel
        before = p.read_text() if p.exists() else ""
        if name in clients:
            hooks_created.setdefault(name, not p.exists())
            hooks[p] = as_json(with_hooks(before, name, True))
        elif name in hooks_created and p.exists():
            doc = with_hooks(before, name, False)
            hooks[p] = None if hooks_created[name] and not doc["hooks"] and set(doc) <= {"hooks", "version"} else as_json(doc)

    # Everything that could refuse has run. From here on only a fault can stop the work, and the state file says what was under way.
    if clients:
        known = {"agents_created": agents_created, "hooks_created": hooks_created}
        put(state_path, as_json({"clients": state["clients"], **known, "files": state["files"],
                                 "writing": {"clients": sorted(clients), "files": {r: digest(d) for r, d in desired.items()}}}))
    for p, data in hooks.items():
        if data is None:  # first: without its file a hook refuses every command
            p.unlink()
        elif not any(project / HOOKS[n] == p for n in clients):
            put(p, data)
    for rel, ours in previous.items():
        if rel not in desired:
            p = project / rel
            if p.exists() and digest(p.read_bytes()) in ours:
                p.unlink()
    for rel, data in desired.items():
        put(project / rel, data)
    if clients:
        put(agents, (cleaned.rstrip() + ("\n\n" if cleaned.strip() else "") + BLOCK + "\n").encode())
        for p, data in hooks.items():
            if data is not None and (not p.exists() or p.read_bytes() != data):
                put(p, data)
        kept_hooks = {n: made for n, made in hooks_created.items() if n in clients}
        put(state_path, as_json({"clients": sorted(clients), "agents_created": agents_created, "hooks_created": kept_hooks,
                                 "files": {r: digest(d) for r, d in desired.items()}}))
    else:
        if cleaned != text:
            if agents_created and not cleaned.strip():
                agents.unlink()
            else:
                put(agents, (cleaned.rstrip() + ("\n" if cleaned.strip() else "")).encode())
        if state_path.exists():
            state_path.unlink()
    return warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", choices=("codex", "cursor", "both"), required=True)
    parser.add_argument("--project-dir", type=Path, required=True)
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    try:
        warnings = update(args.project_dir, args.client, args.uninstall)
    except (OSError, ValueError, KeyError) as e:
        parser.exit(1, f"install_client: {e}\n")
    for warning in warnings:
        print(warning, file=sys.stderr)
    print("AIPERF client configuration updated.")
    if not args.uninstall:
        if args.client != "cursor":
            print("Codex runs a project's hooks only after you allow them: open Codex in the project, type /hooks and trust the aiperf entry. Until then nothing is refused.")
        if args.client != "codex":
            print("Cursor: open the project as a trusted workspace and look for the aiperf entries under Hooks in the settings. Without them nothing is refused.")


if __name__ == "__main__":
    main()
