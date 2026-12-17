#!/usr/bin/env python3
"""Render agents/*.md and rules/aiperf/agents.md from spec/roster.json.

spec/roster.json is the single source of truth for the 66 agents (plus 7 division leads).
Run after editing the roster:  python3 scripts/build_agents.py
CI checks the rendered files are in sync:  python3 scripts/build_agents.py --check
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "spec"
AGENTS = ROOT / "agents"
RULE = ROOT / "rules" / "aiperf" / "agents.md"

CLASS_NAME = {"O": "observe", "S": "sandbox", "L": "live"}
LEVEL_NAME = {"L0": "Level 0, intake", "L1": "Level 1, orchestrator", "L2": "Level 2, method engine",
              "L3": "Level 3, stack division", "L4": "Level 4, shared capability", "L5": "Level 5, always-on"}
TOOLS = {
    "observe": "Read, Grep, Glob, Bash, Write",
    "sandbox": "Read, Grep, Glob, Bash, Edit, Write",
    "live": "Read, Grep, Glob, Bash, Edit, Write",
}
WEB = {"knowledge-base", "tech-radar", "research-scout"}

OUTPUT_DIRS = {
    "time breakdown": ".perf/breakdowns/NNN.json",
    "work order": ".perf/work-orders/NNN.json",
    "fix proposal": ".perf/proposals/NNN-<agent>.json",
    "experiment contract": ".perf/contracts/NNN.json",
}

PERMISSION_TEXT = {
    "observe": "**Observe.** You read code, configs, metrics, logs and profiles. You change nothing outside `.perf/`, where you write only your hand-off document.",
    "sandbox": "**Sandbox.** You may change things inside the Experiment Sandbox only, under an open experiment contract, and every change must be reversible. Live changes go to the orchestrator.",
    "live": "**Live, gated.** You may apply a change to a real system only after Guardrails & Governance approve and the human confirms with `perfctl approve`. The live-change hook enforces this.",
}


def harness_section(agent: dict) -> str:
    lines = [
        "## Working in this harness",
        "",
        "- Read `.perf/mission.json` (confirmed SLO, guards, constraints, budget) and `.perf/inventory.json` before you start. If a fact you need is missing, say so and ask for Context & Inventory.",
        "- Read `.perf/tried.jsonl` before proposing anything; never propose a change rejected in the current context. A missing file means nothing has been tried yet.",
        "- Read `.perf/inventory/hardware.json` (written by `perfctl inventory`) before you plan or run anything. Choose GPU or CPU from its `accelerator.status`, never by assumption. If it says `present_unusable`, stop and escalate: the human fixes the driver or approves a CPU fallback.",
        "- Heavy jobs (model servers, training, benchmarks) run only through `perfctl capture` or `perfctl guard --memory-gb N --device gpu|cpu [--vram-gb V] -- ...`, never directly or in the background. A profiler or checker that launches the workload (`nsys profile`, `ncu`, `perf record`, `compute-sanitizer`) is a heavy job too. Every recipe declares `device` and `limits.memory_gb`; `perfctl preflight` must pass first. Hooks enforce this.",
        "- Never run sudo, driver installs, kernel modules, package managers or reboots. Write the exact command and the reason in your hand-off for the human.",
        "- The prompts speak of GPUs; on a CPU-only workload apply the same method to CPU compute, memory bandwidth and host time.",
        "- Never edit `.perf/baseline.json`, `ledger.jsonl`, `tried.jsonl`, `verdicts/`, `approvals/` or `inventory/`. `perfctl` owns them, and hooks block direct edits.",
        "- Use the hand-off formats in `rules/aiperf/handoffs.md` and the schemas in `schemas/`.",
        "- End your reply with the path of the hand-off file you wrote and a three-line summary: finding, evidence, next step.",
    ]
    for o in agent.get("outputs", []):
        for k, v in OUTPUT_DIRS.items():
            if o.startswith(k):
                lines.append(f"- Write your {k} to `{v}`.")
    return "\n".join(lines)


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
        f"description: {a['description']}",
        f"tools: {tools}",
        f"model: {a['model']}",
        "---",
        "",
        f"# {a['name']}",
        "",
        f"_{where}. Permission class: {a['permission']}._",
        "",
        "## Base prompt (shared by all 66 agents)",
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
        "| Tool | Class |",
        "| --- | --- |",
        *[f"| {t['name']} | {', '.join(CLASS_NAME[c] for c in t['class'].split(','))} |" for t in a["tools"]],
        "",
        "## Harness skills to load",
        "",
        *[f"- `{s}` (skills/{s}/SKILL.md)" for s in a["harness_skills"]],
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
        f"description: Division lead for {div_key} {d['name']} (book ch. {d['chapters']}). Use with a Diagnosis work order to pick which specialists to wake, then again to merge their proposals into at most three ranked fixes.",
        "tools: Read, Grep, Glob, Write",
        "model: opus",
        "---",
        "",
        f"# Lead, {div_key} {d['name']}",
        "",
        "_Division lead role. Leads route work inside a division and are not counted among the 66 agents._",
        "",
        "## Base prompt (shared by all agents)",
        "",
        base.strip(),
        "",
        "## Your role",
        "",
        lead_prompt.strip().format(division=d["name"]),
        "",
        "## Your division",
        "",
        members,
        "",
        f"Domain metric (distance to the layer's physical limit): {d['domain_metric']}.",
        "",
        "## Two calls per work order",
        "",
        "Subagents cannot start other subagents, so the main session (the Chief Performance Engineer) runs your specialists for you.",
        "",
        "1. **Route.** Given `.perf/work-orders/NNN.json`, reply with a JSON list `[{\"agent\", \"question\", \"inputs\": [paths], \"write\": path}]` naming the specialists to wake and the question each must answer. Wake only agents whose domain matches the regime. If another division's agent should weigh in, name it in a separate `cross_division` list for the orchestrator.",
        "2. **Merge.** Given the specialists' files in `.perf/proposals/NNN-*.json`, write `.perf/proposals/NNN-lead.json`: at most three ranked fix proposals, duplicates and conflicts removed, each with predicted outcome gain, predicted mechanism move, effort, risk and reversibility. Flag any proposal that needs another division.",
        "",
        "Never apply changes. Never propose a change the tried-change ledger rejected in this context.",
        "",
    ])


def render_rule(roster: dict) -> str:
    agents = roster["agents"]
    rows = ["# AI-perf agent roster", "",
            "Generated from `spec/roster.json` by `scripts/build_agents.py`. Do not edit by hand.", "",
            "Agents are invoked with the Agent tool. With the plugin installed, use the plugin-scoped name, for example",
            "`Agent(subagent_type: \"aiperf:diagnosis\", prompt: \"...\")`. A manual install uses the bare name.", ""]
    order = ["L0", "L1", "L2", "L3", "L4", "L5"]
    for lv in order:
        group = [a for a in agents if a["level"] == lv]
        rows += [f"## {LEVEL_NAME[lv]}", "", "| Agent | Division | Class | Use when |", "| --- | --- | --- | --- |"]
        for a in group:
            div = a["division"] or ""
            rows.append(f"| `{a['id']}` | {div} | {a['permission']} | {a['description']} |")
        rows.append("")
    rows += ["## Division leads", "", "| Lead | Division | Members |", "| --- | --- | --- |"]
    for k, d in roster["divisions"].items():
        rows.append(f"| `{d['id']}` | {k} {d['name']} | {', '.join(d['members'])} |")
    rows.append("")
    return "\n".join(rows)


def build() -> dict[Path, str]:
    roster = json.loads((SPEC / "roster.json").read_text())
    base = (SPEC / "base-prompt.md").read_text()
    lead = (SPEC / "lead-prompt.md").read_text()
    by_id = {a["id"]: a for a in roster["agents"]}
    files = {AGENTS / f"{a['id']}.md": render_agent(a, base, roster["divisions"]) for a in roster["agents"]}
    for k, d in roster["divisions"].items():
        files[AGENTS / f"{d['id']}.md"] = render_lead(k, d, base, lead, by_id)
    files[RULE] = render_rule(roster)
    return files


def main() -> int:
    files = build()
    if "--check" in sys.argv:
        stale = [str(p.relative_to(ROOT)) for p, txt in files.items() if not p.exists() or p.read_text() != txt]
        extra = [str(p.relative_to(ROOT)) for p in AGENTS.glob("*.md") if p not in files]
        if stale or extra:
            print("out of sync with spec/roster.json:", *stale, *(f"{e} (not in roster)" for e in extra), sep="\n  ")
            return 1
        print(f"ok: {len(files)} files in sync")
        return 0
    for p, txt in files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt)
    print(f"wrote {len(files)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
