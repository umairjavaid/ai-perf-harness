"""Feature flags for engine changes that are kept only if an evaluation shows they help.

Every flag starts off. A flag is read from the environment first (AIPERF_FLAG_<NAME>, for example
AIPERF_FLAG_DEAD_ENDS=block), then from config/flags.json at the plugin root ({"dead_ends": "block"}),
so an experiment arm can switch a flag by writing that file. Unknown values fall back to off.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

FLAGS = {
    # Cross-mission "do not try" list: a change rejected in an earlier mission in the same environment.
    "dead_ends": ("off", "warn", "block"),
    # Nsight Compute labelling: the contract's regime must match what the counters say.
    "ncu_label": ("off", "warn", "check"),
    # Kernel changes must name correctness checks at shapes beyond the benchmark's.
    "shape_coverage": ("off", "warn", "block"),
    # Hybrid search: several candidates per round on cheap, isolated layers; one change at a time elsewhere.
    "parallel_search": ("off", "on"),
    # Numerics-changing inference work must carry a token-distribution guard against the stock model.
    "distribution_guard": ("off", "warn", "block"),
    # Act on the detected model type (agents, next step, accuracy check). A type declared in workload.json is always used.
    "model_types": ("off", "on"),
    # After a performance request, refuse the first project edit made without a mission, once per request.
    "mission_gate": ("off", "once"),
    # Ideas from ecc (docs/ECC_LESSONS.md). Records that only watch: a token and dollar estimate per session from its transcript,
    # every tool call, a desktop alert when a turn ends.
    "cost_log": ("off", "on"),
    "tool_log": ("off", "on"),
    "notify": ("off", "on"),
    # Gates from ecc: the project's tests and check settings stay as they are while a mission is open, and git hooks are not skipped;
    # the first edit of each file on the light route names the measured part it targets; approved learned rules refuse a command.
    "protect_checks": ("off", "on"),
    "edit_facts": ("off", "on"),
    "learned_rules": ("off", "on"),
    # Hybrid search: each candidate's builds and reference checks run in its own git worktree (ecc's worktree per worker); timing does not.
    "search_worktrees": ("off", "on"),
    # An advisory second review on another model, recorded and shown in the report; never part of a verdict (ecc's Santa loop).
    "second_review": ("off", "on"),
}

CONFIG = Path(__file__).resolve().parents[2] / "config" / "flags.json"


def _file() -> dict:
    try:
        doc = json.loads(CONFIG.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def get(name: str) -> str:
    allowed = FLAGS[name]
    raw = os.environ.get(f"AIPERF_FLAG_{name.upper()}")
    if raw is None:
        raw = _file().get(name)
    val = str(raw if raw is not None else "off").strip().lower()
    return val if val in allowed else "off"


def on(name: str) -> bool:
    return get(name) != "off"


def listing() -> dict:
    return {n: {"value": get(n), "allowed": list(v)} for n, v in FLAGS.items()}
