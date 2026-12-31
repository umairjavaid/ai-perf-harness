"""What model calls would cost at Anthropic's API list prices, for `perfctl story` and `perfctl missions`.

An estimate, and it goes stale: LISTED is the day the table was read from the public price page. A model without a price is named as such and makes
the sum "not known" instead of too low. Someone with a subscription does not pay by the token. Partner platforms, contracts and models that are
newer than the table: AIPERF_PRICES names a JSON file such as {"claude-opus-5-6": {"input": 4, "output": 20, "cache_read": 0.2}} that goes
before the table. Nothing here judges, refuses or limits anything.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

LISTED = "2026-12-28"
SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"
WRITE_5M, WRITE_1H = 1.25, 2.0  # times the input price, for every model
FAST = 2.0                      # fast mode doubles every price of the models that have it
LONG = 100_000                  # tokens of one prompt, the cached ones included; only for models with a "long" price

# Dollars per million tokens: input, output, cache read.
_LIST = {
    "claude-fable-5-2": (8, 40, 0.20), "claude-mythos-5-2": (8, 40, 0.20), "claude-fable-5-1": (10, 50, 0.25), "claude-mythos-5-1": (10, 50, 0.25),
    "claude-fable-5": (10, 50, 1.00), "claude-mythos-5": (10, 50, 1.00),
    "claude-opus-5-6": (4, 20, 0.20), "claude-opus-5-5": (4, 20, 0.20), "claude-opus-5": (5, 25, 0.50), "claude-opus-4-8": (5, 25, 0.50),
    "claude-opus-4-7": (5, 25, 0.50), "claude-opus-4-6": (5, 25, 0.50), "claude-opus-4-5": (5, 25, 0.50), "claude-opus-4-1": (15, 75, 1.50),
    "claude-sonnet-5-6": (2, 10, 0.10), "claude-sonnet-5-5": (2, 10, 0.10), "claude-sonnet-5": (2, 10, 0.20), "claude-sonnet-4-6": (3, 15, 0.30),
    "claude-sonnet-4-5": (3, 15, 0.30), "claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-haiku-4-5": (1, 5, 0.10),
}
PRICES = {k: dict(zip(("input", "output", "cache_read"), v)) for k, v in _LIST.items()}
PRICES["claude-haiku-5-5"]["long"] = {"input": 0.50, "output": 2.50, "cache_read": 0.05}


def _fits(p) -> bool:
    return isinstance(p, dict) and all(isinstance(p.get(k), (int, float)) and not isinstance(p.get(k), bool) and p[k] >= 0 for k in ("input", "output", "cache_read"))


def table() -> tuple[dict, str]:
    """(prices, where they come from). A file that cannot be read is said, not passed over."""
    path = os.environ.get("AIPERF_PRICES")
    if not path:
        return PRICES, f"API list prices of {LISTED}"
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        own = {k: v for k, v in doc.items() if _fits(v) and ("long" not in v or _fits(v["long"]))}
    except (OSError, ValueError, AttributeError):
        own = {}
    if not own:
        return PRICES, f"API list prices of {LISTED}, because the file that AIPERF_PRICES names holds no price that can be read"
    return {**PRICES, **own}, f"your price file, then API list prices of {LISTED}"


def of(model: str, prices: dict) -> dict | None:
    """The price of a model id as the client writes it: `claude-opus-5-5[1m]`, `us.anthropic.claude-haiku-4-5-20251001-v1:0`. A version that the table
    does not hold has no price: claude-opus-5-9 is not claude-opus-5."""
    name = re.sub(r"\[.*?\]", "", model.removesuffix(" (fast)")).split("/")[-1]
    name = name[name.find("claude-"):] if "claude-" in name else name
    if name in prices:
        return prices[name]
    name = re.sub(r"(?:[-@]\d{8})?(?:-v\d+)?(?::\d+)?$", "", name)
    return prices.get(name)


def usd(call: list, prices: dict) -> float | None:
    """The dollars of one row of usage.json, or None when its model has no price. A row without the eighth place cannot tell the two kinds of cache
    writes apart; they count as the cheaper one."""
    model, (new, read, wrote, out) = call[2], call[3:7]
    p = of(model, prices)
    if p is None:
        return None
    p = p["long"] if "long" in p and new + read + wrote > LONG else p
    hour = min(wrote, call[7]) if len(call) > 7 and call[7] else 0
    total = p["input"] * (new + WRITE_5M * (wrote - hour) + WRITE_1H * hour) + p["cache_read"] * read + p["output"] * out
    return total / 1e6 * (FAST if model.endswith(" (fast)") else 1)


def total(calls: list, prices: dict) -> tuple[float | None, list[str]]:
    """(dollars, models without a price). None as soon as one model has none: a sum without it would be too low."""
    sums = [(usd(c, prices), c[2]) for c in calls]
    missing = sorted({m or "a model without a name" for x, m in sums if x is None})
    return (None if missing else round(sum(x for x, _ in sums), 6)), missing


def shown(x: float | None) -> str:
    return "not known" if x is None else "under $0.01" if 0 < x < 0.01 else f"${x:.2f}"
