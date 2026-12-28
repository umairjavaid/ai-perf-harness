"""A second reviewer on another model, for what perfctl cannot measure (an idea from ecc's Santa loop).

Advisory only, flag `second_review` (off by default). A measured verdict decides whether a change is kept; a reviewer
cannot overrule it. What a reviewer adds is what numbers miss: a kernel that is numerically unsafe on inputs the benchmark
never ran, a quantization that changes rare answers. `perfctl review add` records one review per model; reviews by two
different models with no shared context count as "two reviewers"; any "concern" is shown by `perfctl review` and in the report.
Whether this helps is tested in aiperf-bench experiment E4 before the flag may default on.
"""
from __future__ import annotations

from .state import Mission, append_jsonl, now_iso

VERDICTS = ("ok", "concern")
NUMERIC_LAYERS = {"kernel", "compiler_flags", "quantization", "precision", "numerics", "attention"}


def path(m: Mission):
    return m.root / "reviews.jsonl"


def add(m: Mission, iteration: int, model: str, verdict: str, note: str, reviewer: str | None) -> dict:
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {', '.join(VERDICTS)}")
    if len((note or "").strip()) < 20:
        raise ValueError("a review needs a note of 20 characters or more: what was checked and what was found")
    row = {"at": now_iso(), "iteration": int(iteration), "model": model, "verdict": verdict, "note": note.strip()[:2000],
           "reviewer": reviewer, "advisory": True}
    append_jsonl(path(m), row)
    return row


def of(m: Mission, iteration: int | None = None) -> list[dict]:
    import json
    p = path(m)
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if iteration is None or r.get("iteration") == iteration:
            rows.append(r)
    return rows


def summary(m: Mission, iteration: int) -> dict:
    rows = of(m, iteration)
    models = sorted({r.get("model") for r in rows if r.get("model")})
    concerns = [r for r in rows if r.get("verdict") == "concern"]
    return {"iteration": iteration, "reviews": len(rows), "models": models, "two_reviewers": len(models) >= 2,
            "concerns": [f"{r['model']}: {r['note'][:200]}" for r in concerns], "advisory": True}


def wanted(contract: dict) -> bool:
    """A change whose risk numbers may not show: kernels, compiler flags, precision."""
    ch = contract.get("change") or {}
    return str(ch.get("layer") or "").lower() in NUMERIC_LAYERS or contract.get("change_type") in ("kernel", "precision", "quantization")
