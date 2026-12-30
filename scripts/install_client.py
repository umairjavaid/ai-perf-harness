#!/usr/bin/env python3
"""Install AIPERF project-local instructions and roles for Codex or Cursor."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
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
Read role playbooks in `.aiperf/runtime/agents/` as needed. The main agent
owns the mission and collects specialist findings. Use available native
subagents for bounded independent work when appropriate.

Use the light route with this integration. Obtain the user's goal confirmation
through the documented human command. Do not invent delegation records or
claim the Claude Code lifecycle integration is active. If a full-team mission
requires unavailable lifecycle records, report the limitation.
{END}"""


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


def portable(body):
    return body.replace("${CLAUDE_PLUGIN_ROOT}", ".aiperf/runtime").replace("aiperf:", "aiperf_")


def plan(clients):
    files = {}
    for folder in ("scripts/aiperf", "spec", "schemas", "skills", "agents", "commands", "rules", "contexts", "docs"):
        for src in sorted((ROOT / folder).rglob("*")):
            if src.is_file() and "__pycache__" not in src.parts and src.suffix != ".pyc":
                files[".aiperf/runtime/" + src.relative_to(ROOT).as_posix()] = src.read_bytes()
    files[".aiperf/runtime/scripts/perfctl.py"] = (ROOT / "scripts/perfctl.py").read_bytes()
    for src in sorted((ROOT / "skills").glob("*/SKILL.md")):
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

Run commands from the project root. Use
`python3 .aiperf/runtime/scripts/perfctl.py` as the engine.

Read `.aiperf/runtime/skills/perf-method-loop/SKILL.md` for the experiment
method. Use the relevant `aiperf-*` skills and role playbooks in
`.aiperf/runtime/agents/` for domain guidance.

1. Identify the workload, representative command, expected output and goal.
2. Use `perfctl start --help` to prepare a light mission with an output
   comparison or numeric guard and explicit work to preserve.
3. Ask the user to run the displayed confirmation command.
4. Run `perfctl measure` for the baseline. Make one measured change, then
   run `perfctl check` with the hypothesis. Follow the engine's result.
5. Use `perfctl close` when the mission is complete and report measured results.

Native specialists can be used for analysis. Their lifecycle is not recorded
by this adapter, so full-team missions requiring those records are unsupported.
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
        role, desc = src.stem, fields.get("description", src.stem)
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


def update(project, client, uninstall=False):
    project = project.resolve()
    if not project.is_dir():
        raise ValueError("project directory must already exist")
    state_path = project / STATE
    state = json.loads(state_path.read_text()) if state_path.exists() else {"clients": [], "files": {}}
    clients = set(state["clients"])
    requested = {"codex", "cursor"} if client == "both" else {client}
    clients = clients - requested if uninstall else clients | requested
    desired = plan(clients) if clients else {}
    previous = state["files"]
    warnings = []
    for rel, expected in previous.items():
        p = project / rel
        if p.exists() and digest(p.read_bytes()) != expected:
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
    for rel, expected in previous.items():
        if rel not in desired:
            p = project / rel
            if p.exists() and digest(p.read_bytes()) == expected:
                p.unlink()
    for rel, data in desired.items():
        p = project / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    if clients:
        agents.write_text(cleaned.rstrip() + ("\n\n" if cleaned.strip() else "") + BLOCK + "\n")
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"clients": sorted(clients), "agents_created": agents_created, "files": {r: digest(d) for r, d in desired.items()}}, indent=2) + "\n")
    else:
        if cleaned != text:
            if agents_created and not cleaned.strip():
                agents.unlink()
            else:
                agents.write_text(cleaned.rstrip() + ("\n" if cleaned.strip() else ""))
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


if __name__ == "__main__":
    main()
