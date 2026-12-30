#!/usr/bin/env python3
"""Render roles/*.md, agents/specialist.md and rules/aiperf/agents.md from spec/roster.json.

spec/roster.json is the single source of truth for the agents and the division leads.
Run after editing the roster:  python3 scripts/build_agents.py
CI checks the rendered files are in sync:  python3 scripts/build_agents.py --check
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "spec"
AGENTS = ROOT / "roles"          # one file per agent, read by `perfctl agent <name>` when it is called
LISTED = ROOT / "agents" / "specialist.md"  # the only one that Claude Code lists in every request (D-039)
RULE = ROOT / "rules" / "aiperf" / "agents.md"

CLASS_NAME = {"O": "observe", "S": "sandbox", "L": "live"}
LEVEL_NAME = {"L0": "Level 0, intake", "L1": "Level 1, orchestrator", "L2": "Level 2, method engine",
              "L3": "Level 3, stack division", "L4": "Level 4, cross-cutting check (called at a named step of the loop)",
              "L5": "Level 5, on demand (called by a command or when a stop rule asks)"}
TOOLS = {
    "observe": "Read, Grep, Glob, Bash, Write",
    "sandbox": "Read, Grep, Glob, Bash, Edit, Write",
    "live": "Read, Grep, Glob, Bash, Edit, Write",
}
WEB = {"research-scout", "capacity-planning"}
# Claude Code replaces this in agent, skill and command text when it loads the plugin; scripts/install.py does it for a
# manual install. A bare `skills/x` or `rules/x` path would point into the user's project, where the file does not exist.
HARNESS = "${CLAUDE_PLUGIN_ROOT}"
LEAD_SKILLS = ["amdahl-prioritization"]

OUTPUT_DIRS = {
    "time breakdown": ".perf/breakdowns/NNN.json",
    "work order": ".perf/work-orders/NNN.json",
    "fix proposal": ".perf/proposals/NNN-<agent>.json",
    "experiment contract": ".perf/contracts/NNN.json",
}

PERMISSION_TEXT = {
    "observe": "**Observe.** You read code, configs, metrics, logs and profiles. You change nothing outside `.perf/`, where you write only your hand-off document.",
    "sandbox": "**Sandbox.** You may change project code and config only under an open experiment contract, run heavy work only through `perfctl capture` or `perfctl guard`, and every change must be reversible. Live changes go to the orchestrator.",
    "live": "**Live, gated.** You may apply a change to a real system only after `guardrails-governance` wrote the approval request and the human confirmed it with `perfctl approve`. The live-change hook enforces this.",
}


def read_first(names: list) -> str:
    """The skills are left out of every session's context (`disable-model-invocation`), which also keeps Claude Code from loading them with an agent. One command reads them."""
    return f"Read them first, in one call: `python3 \"{HARNESS}/scripts/perfctl.py\" skill {' '.join(names)}`. `perfctl skill` alone lists the others."


def paths_note() -> list:
    return [f"- `perfctl` below means `python3 \"{HARNESS}/scripts/perfctl.py\"`.",
            f"- Hand-off formats: read `{HARNESS}/rules/aiperf/handoffs.md` and the schema for your document in `{HARNESS}/schemas/`."]


def harness_section(agent: dict) -> str:
    lines = [
        "## Working in this harness",
        "",
        *paths_note(),
        "- Read `.perf/mission.json` (confirmed SLO, guards, constraints, budget) and `.perf/workload.json` before you start. If a fact you need is missing, say so under `needs` in your hand-off; the orchestrator routes it. Do not call another agent yourself.",
        "- Read `.perf/tried.jsonl` before proposing anything; never propose a change rejected in the current context. A missing file means nothing has been tried yet.",
        "- Read `.perf/inventory/hardware.json` (written by `perfctl inventory`) before you plan or run anything. Choose GPU or CPU from its `accelerator.status`, never by assumption. If it says `present_unusable`, stop and escalate, unless the program uses no GPU: the human fixes the driver or approves a CPU fallback.",
        "- Heavy jobs (model servers, training, benchmarks) run only through `perfctl capture` or `perfctl guard --memory-gb N --device gpu|cpu [--vram-gb V] -- ...`, never directly or in the background. A profiler or checker that launches the workload (`nsys profile`, `ncu`, `perf record`, `compute-sanitizer`) is a heavy job too. Every recipe declares `device` and `limits.memory_gb`; `perfctl preflight` must pass first. Hooks enforce this.",
        "- Never run sudo, driver installs, kernel modules, package managers or reboots. Write the exact command and the reason in your hand-off for the human.",
        "- The prompts speak of GPUs; on a CPU-only workload apply the same method to CPU compute, memory bandwidth and host time.",
        "- Never edit `.perf/baseline.json`, `ledger.jsonl`, `tried.jsonl`, `verdicts/`, `approvals/` or `inventory/`. `perfctl` owns them, and hooks block direct edits.",
        "- Asked with `perfctl brief`: you are an adviser on the light route. The brief's rules go before every other rule here: change nothing, write no hand-off file, answer in the brief's form.",
        "- End your reply with the path of the hand-off file you wrote and a three-line summary: finding, evidence, next step.",
    ]
    for o in agent.get("outputs", []):
        for k, v in OUTPUT_DIRS.items():
            if o.startswith(k):
                lines.append(f"- Write your {k} to `{v}`.")
    return "\n".join(lines)


def tool_how(t: dict) -> str:
    parts = []
    if t.get("cmd"):
        parts.append("`" + t["cmd"].replace("|", "\\|") + "`")
    if t.get("file"):
        ours = t["file"].split("/")[0] in ("skills", "rules", "schemas", "examples", "spec", "scripts")
        parts.append("file: `" + (HARNESS + "/" if ours else "") + t["file"] + "`")
    return "; ".join(parts)


def applies_text(a: dict) -> str:
    w = a.get("applies_when") or {}
    bits = []
    if w.get("min_gpus"):
        bits.append(f"at least {w['min_gpus']} GPUs")
    if w.get("min_nodes"):
        bits.append(f"at least {w['min_nodes']} nodes")
    if w.get("needs"):
        bits.append("needs " + ", ".join(w["needs"]))
    if w.get("needs_any"):
        bits.append("needs one of " + ", ".join(w["needs_any"]))
    if w.get("model_types"):
        bits.append("models of the kind " + " or ".join(w["model_types"]))
    if w.get("task"):
        bits.append(" or ".join(w["task"]) + " tasks")
    return "; ".join(bits)


def applies_section(a: dict) -> list:
    if not a.get("applies_when"):
        return []
    return ["", "## When you apply", "",
            f"Only when the machine and task match: {applies_text(a)}. `perfctl roster --applicable` decides, and the hook blocks a "
            "delegation to you in a mission where you do not apply. If you were called anyway, say so and stop."]


def short(text: str) -> str:
    """The description Claude Code repeats in every request: what the agent does, and nothing more. When to call it stands in the guides, the commands and rules/aiperf/agents.md."""
    first = re.split(r": |(?<=\w)\. ", text, maxsplit=1)[0].rstrip(".")
    return re.sub(r"\s*\([^)]*\)", "", first) + "."


def render_agent(a: dict, base: str, divisions: dict) -> str:
    tools = TOOLS[a["permission"]]
    if a["id"] in WEB:
        tools += ", WebSearch, WebFetch"
    where = LEVEL_NAME[a["level"]]
    if a["division"]:
        where += f" {a['division']} {divisions[a['division']]['name']}"
    out = [
        "---",
        f"name: {a['id']}",
        f"description: {short(a['description'])}",
        f"tools: {tools}",
        f"model: {a['model']}",
        "---",
        "",
        f"# {a['name']}",
        "",
        f"_{where}. Permission class: {a['permission']}._",
        "",
        "## Base prompt (shared by all agents)",
        "",
        base.strip(),
        "",
        "## Your role",
        "",
        a["role_prompt"],
        "",
        "## Permission",
        "",
        PERMISSION_TEXT[a["permission"]],
        "",
        "## Skills",
        "",
        *[f"- {s}" for s in a["skills"]],
        "",
        "## Tools",
        "",
        "Every tool here is a real command or a file. If one is missing on this machine (`tools` in `.perf/inventory/hardware.json`), say so and use the next best.",
        "",
        "| Tool | Class | How |",
        "| --- | --- | --- |",
        *[f"| {t['name']} | {', '.join(CLASS_NAME[c] for c in t['class'].split(','))} | {tool_how(t)} |" for t in a["tools"]],
        *applies_section(a),
        "",
        "## Harness skills",
        "",
        read_first(a["harness_skills"]),
        "",
        "## Hand-off output",
        "",
        *[f"- {o}" for o in a["outputs"]],
        "",
        "## How you are scored",
        "",
        f"- Success metric: {a['success_metric']}",
        f"- Failure signal: {a['failure_signal']}",
        "",
        harness_section(a),
        "",
    ]
    return "\n".join(out)


def render_lead(div_key: str, d: dict, base: str, lead_prompt: str, agents: dict) -> str:
    members = "\n".join(f"- `{m}`: {agents[m]['description']}" for m in d["members"])
    return "\n".join([
        "---",
        f"name: {d['id']}",
        f"description: Division lead for {div_key} {d['name']}.",
        "tools: Read, Grep, Glob, Bash, Write",
        "model: opus",
        "---",
        "",
        f"# Lead, {div_key} {d['name']}",
        "",
        "_Division lead role. Leads route work inside a division with three or more specialists._",
        "",
        "## Base prompt (shared by all agents)",
        "",
        base.strip(),
        "",
        "## Your role",
        "",
        lead_prompt.strip().format(division=d["name"]),
        "",
        read_first(LEAD_SKILLS),
        "",
        "## Your division",
        "",
        members,
        "",
        f"Domain metric (distance to the layer's physical limit): {d['domain_metric']}.",
        "",
        "## Two calls per work order",
        "",
        "The main session (the Chief Performance Engineer) runs your specialists for you, so that every delegation is logged and gated in one place. Do not start them yourself.",
        "",
        "1. **Route.** Given `.perf/work-orders/NNN.json` and the output of `perfctl roster --applicable` (choose only from that list), reply with a JSON list `[{\"agent\", \"question\", \"inputs\": [paths], \"write\": path}]` naming the specialists to wake and the question each must answer. Wake only agents whose domain matches the regime. If another division's agent should weigh in, name it in a separate `cross_division` list for the orchestrator.",
        "2. **Merge.** Given the specialists' files in `.perf/proposals/NNN-*.json`, write `.perf/proposals/NNN-lead.json`: at most three ranked fix proposals, duplicates and conflicts removed, each with predicted outcome gain, predicted mechanism move, effort, risk and reversibility. Flag any proposal that needs another division.",
        "",
        "Never apply changes. Never propose a change the tried-change ledger rejected in this context.",
        "",
        *paths_note()[1:],
        "",
    ])


def render_listed() -> str:
    return "\n".join([
        "---",
        "name: specialist",
        "description: Any AIPERF agent. Start the prompt with its name; a guide names it, `perfctl agent` lists them.",
        "tools: Read, Grep, Glob, Bash, Edit, Write, WebSearch, WebFetch",
        "model: inherit",
        "---",
        "",
        "# Specialist",
        "",
        "Your prompt starts with the name of one agent of the AIPERF team, such as `diagnosis` or `collectives-network`. Before anything else run",
        "",
        f"`python3 \"{HARNESS}/scripts/perfctl.py\" agent <that name>`",
        "",
        "What it prints is your role: its rules, tools, limits and form of answer hold for you as if they stood here. An agent of the class \"observe\" changes nothing in the project. If the prompt names no agent, run the command without a name, "
        "take the one that fits the question and say which one you took.",
        "",
    ])


def render_rule(roster: dict) -> str:
    agents = roster["agents"]
    rows = ["# AI-perf agent roster", "",
            "Generated from `spec/roster.json` by `scripts/build_agents.py`. Do not edit by hand.", "",
            "All are called through one entry of the Agent tool, so that their list costs nothing while nobody needs it. The prompt starts with the agent's name:",
            "`Agent(subagent_type: \"aiperf:specialist\", prompt: \"diagnosis: ...\")`. A manual install uses the bare name `specialist`.",
            "`perfctl agent <name>` prints an agent's instructions.", ""]
    order = ["L0", "L1", "L2", "L3", "L4", "L5"]
    for lv in order:
        group = [a for a in agents if a["level"] == lv]
        rows += [f"## {LEVEL_NAME[lv]}", "", "| Agent | Division | Class | Use when |", "| --- | --- | --- | --- |"]
        for a in group:
            div = a["division"] or ""
            when = applies_text(a)
            rows.append(f"| `{a['id']}` | {div} | {a['permission']} | {a['description']}{' Applies only with: ' + when + '.' if when else ''} |")
        rows.append("")
    rows += ["## Division routing", "",
             "A division with a lead is routed in two calls (route, then merge). A division without a lead has one or two",
             "specialists: the orchestrator calls them directly with the work order.", "",
             "| Division | Lead | Members |", "| --- | --- | --- |"]
    for k, d in roster["divisions"].items():
        lead = f"`{d['id']}`" if d.get("lead") else "none (direct)"
        rows.append(f"| {k} {d['name']} | {lead} | {', '.join(d['members'])} |")
    rows.append("")
    return "\n".join(rows)


def build() -> dict[Path, str]:
    roster = json.loads((SPEC / "roster.json").read_text())
    base = (SPEC / "base-prompt.md").read_text()
    lead = (SPEC / "lead-prompt.md").read_text()
    by_id = {a["id"]: a for a in roster["agents"]}
    files = {AGENTS / f"{a['id']}.md": render_agent(a, base, roster["divisions"]) for a in roster["agents"]}
    for k, d in roster["divisions"].items():
        if d.get("lead"):
            files[AGENTS / f"{d['id']}.md"] = render_lead(k, d, base, lead, by_id)
    files[RULE] = render_rule(roster)
    files[LISTED] = render_listed()
    return files


def lint() -> list:
    """Every tool must be something an agent can actually run or read."""
    roster = json.loads((SPEC / "roster.json").read_text())
    errs = [f"{a['id']}: tool '{t['name']}' has neither cmd nor file" for a in roster["agents"] for t in a["tools"]
            if not (t.get("cmd") or t.get("file"))]
    ids = {a["id"] for a in roster["agents"]}
    for k, d in roster["divisions"].items():
        errs += [f"division {k}: unknown member {m}" for m in d["members"] if m not in ids]
    return errs


def main() -> int:
    errs = lint()
    if errs:
        print("spec/roster.json is invalid:", *errs, sep="\n  ")
        return 1
    files = build()
    if "--check" in sys.argv:
        stale = [str(p.relative_to(ROOT)) for p, txt in files.items() if not p.exists() or p.read_text() != txt]
        extra = [str(p.relative_to(ROOT)) for p in [*AGENTS.glob("*.md"), *LISTED.parent.glob("*.md")] if p not in files]
        if stale or extra:
            print("out of sync with spec/roster.json:", *stale, *(f"{e} (not in roster)" for e in extra), sep="\n  ")
            return 1
        print(f"ok: {len(files)} files in sync")
        return 0
    for p in [*AGENTS.glob("*.md"), *LISTED.parent.glob("*.md")]:
        if p not in files:
            p.unlink()  # an agent removed from the roster
    for p, txt in files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt)
    print(f"wrote {len(files)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
