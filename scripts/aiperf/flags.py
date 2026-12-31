"""Feature flags for engine changes that are kept only if an evaluation shows they help.

Every flag but those in DEFAULT starts off. A flag is read from the environment first (AIPERF_FLAG_<NAME>, for example
AIPERF_FLAG_DEAD_ENDS=block), then from config/flags.json at the plugin root ({"dead_ends": "block"}),
so an experiment arm can switch a flag by writing that file. Unknown values fall back to the default.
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
    # /perf names the specialist for the largest part as the next step (D-032). On by the owner's decision; "off" is for comparisons.
    "specialists": ("off", "on"),
    # After /perf, a hook opens the record for a system from the first command that measures it (D-033). `perfctl decline` ends it; "off" is for comparisons.
    "open_record": ("off", "on"),
    # The light route goes on with an unconfirmed goal, marked as provisional in the record (D-037). "off" waits for the user, as the team routes always do.
    "provisional_goal": ("off", "on"),
    # Code keeps the record from the moment /perf is typed, whatever Claude runs, and `perfctl finish` compares afterwards (D-038). "off" is the light route with its steps.
    "trace": ("off", "on"),
    # AIPERF records and guards, and says nothing about how to work: no principles, no names of guides, no remarks on numbers (D-039). "off" brings them back.
    "quiet": ("off", "on"),
    # The record holds sizes, reasons, order and the six responsibilities, and a change without a reason is sent back once (D-040).
    "proof": ("off", "on"),
    # The working practices of the book's key takeaways, checked beside the steps (D-041). On because the owner asked for them; "off" is for comparisons.
    "practices": ("off", "on"),
    # A change that alters rounding or precision a little and can be undone may be tried before the user's yes; it stays only with it. "off": ask first. The owner's decision, not made yet.
    "try_inexact": ("off", "on"),
    # At the end of a turn a quick program is compared by code, without a step of Claude's (D-038). "off": Claude is asked once to run `finish`.
    "trace_loop": ("off", "on"),
    # With /perf the hook names the guides that are near the user's words (D-038).
    "trace_guide": ("off", "on"),
    # An agent that did not do the work reads the finished record once (D-038).
    "checker": ("off", "on"),
    # Refuse to judge a version that also changed tests or test settings, until restored or changed during `perfctl pause` (D-035).
    "protect_checks": ("off", "on"),
    # Offer `perfctl copies` for writing and comparing ideas side by side (D-036).
    "side_by_side": ("off", "on"),
}

DEFAULT = {"specialists": "on", "open_record": "on", "provisional_goal": "on", "trace": "on", "quiet": "on", "proof": "on", "practices": "on", "trace_loop": "on", "trace_guide": "on"}  # every other flag starts off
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
    start = DEFAULT.get(name, "off")
    val = str(raw if raw is not None else start).strip().lower()
    return val if val in allowed else start


def on(name: str) -> bool:
    return get(name) != "off"


def listing() -> dict:
    return {n: {"value": get(n), "allowed": list(v)} for n, v in FLAGS.items()}
