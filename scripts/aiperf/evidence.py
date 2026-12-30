"""Whether the profile behind a contract is about the program as it is now, and whether the contract reads it truly.

Three checks for the share a contract targets, used by `perfctl verdict` (refuses) and the contract hook (refuses early):

- fresh: a profile taken before the last accepted change describes a program that no longer exists. A profile registered by
  `perfctl profile` must be unaltered (same SHA-256) and registered after the last accept; an unregistered evidence file must
  be newer than it (its time stamp: this catches a reused file, not a forged time).
- claimed share: the contract's bottleneck.share must be the measured one, within SHARE_SLACK. The predicted gain and the
  ledger are built from it.
- order: when another measured share that is not parked is clearly larger (5 points more share, and a quarter more to gain), the
  contract says why it goes first anyway in bottleneck.why_not_top (a dependency, cheaper evidence, lower risk, far less work).
"""
from __future__ import annotations

from pathlib import Path

from .state import read_json

SHARE_SLACK = 0.05  # absolute: breakdowns round, and a profile and its table can differ by a point or two
CLEARLY_LARGER = 0.05  # a share at least this much larger (absolute) and ranked first needs a reason to be passed over
GAIN_MARGIN = 1.25  # ... and with clearly more to gain: a near tie is the planner's call
MIN_REASON = 15


def last_accept(root: Path) -> str:
    vs = [read_json(p) or {} for p in sorted((Path(root) / "verdicts").glob("*.json"))]
    return max([v.get("judged_at", "") for v in vs if v.get("verdict") == "accept"] or [""])


def _iso(ts: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).replace(microsecond=0).isoformat()


def stale(root: Path, item: dict) -> str | None:
    """Why the evidence of this share is not about the current version, or None."""
    from . import profiler, stoprules
    p = stoprules.evidence_path(item, root)
    if not p:
        return None  # the caller already refuses a missing file
    since = last_accept(root)
    try:
        rp = p.resolve()
    except OSError:
        return None
    entries = [e for e in profiler.registered(Path(root)) if e.get("file") and (Path(root) / e["file"]).resolve() == rp]
    if entries:
        e = entries[-1]
        if not e.get("ok"):
            return f"its evidence {e['file']} is a profile perfctl recorded as not usable"
        if e.get("sha256") and profiler.sha256(p) != e["sha256"]:
            return f"its evidence {e['file']} changed after `perfctl profile` registered it"
        if since and str(e.get("at", "")) < since:
            return (f"its evidence {e['file']} was profiled at {e.get('at')}, before the change accepted at {since}: it describes the "
                    "old version. Profile the current one (`perfctl profile`) and write the breakdown from that")
        return None
    if since and _iso(p.stat().st_mtime) < since:
        return (f"its evidence {item.get('evidence_file')} dates from {_iso(p.stat().st_mtime)}, before the change accepted at {since}: "
                "it describes the old version. Profile the current one")
    return None


def problems(root: Path, c: dict, bd: dict, parked: list[str] | None = None) -> list[str]:
    """What is wrong with how contract `c` reads breakdown `bd`. Correctness contracts target a defect, not a share."""
    from . import stoprules
    if c.get("change_type") == "correctness" or not bd or not bd.get("items"):
        return []
    b = c.get("bottleneck") if isinstance(c.get("bottleneck"), dict) else {}
    target = next((i for i in bd["items"] if i.get("name") == b.get("name")), None)
    if not target:
        return []  # named elsewhere: the caller says the name is not a measured share
    out = []
    why = stale(root, target)
    if why:
        out.append(f"the profile behind '{target['name']}' is out of date: {why}")
    claimed, measured = b.get("share"), target.get("share")
    if isinstance(claimed, (int, float)) and isinstance(measured, (int, float)) and abs(claimed - measured) > SHARE_SLACK:
        out.append(f"bottleneck.share is {claimed:g}, but breakdown {bd.get('iteration', '?')} measured {measured:g} for '{target['name']}'. "
                   "Use the measured share: the predicted gain and the ledger are built from it")
    ranked = [r for r in stoprules.rank(bd, parked) if not r["parked"] and r["name"] != target["name"]
              and stoprules.profiler_of(next(i for i in bd["items"] if i.get("name") == r["name"]))]
    mine = next(r for r in stoprules.rank(bd, parked) if r["name"] == target["name"])
    metric = lambda r: r["ceiling_gain_pct"] if r["ceiling_gain_pct"] is not None else r["share"] * 100.0  # noqa: E731
    ahead = [r for r in ranked if metric(r) > metric(mine) * GAIN_MARGIN and r["share"] - float(measured or 0) >= CLEARLY_LARGER]
    reason = str(b.get("why_not_top") or "").strip()
    if ahead and len(reason) < MIN_REASON:
        top = ahead[0]
        ceiling = f", at most {top['ceiling_x']}x" if top["ceiling_x"] is not None else ", ceiling unconfirmed"
        out.append(f"'{top['name']}' ({top['share']:.0%}{ceiling}) ranks ahead of '{target['name']}' "
                   f"({float(measured or 0):.0%}). Work on the largest share first, or say in bottleneck.why_not_top why this one goes first "
                   "(it blocks the larger one, its evidence is cheaper, the larger one is riskier, ...)")
    return out
