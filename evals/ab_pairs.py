#!/usr/bin/env python3
"""Simulated A/B: before and after runs taken one after the other, against `perfctl capture-pair`'s alternating rounds.

  python3 evals/ab_pairs.py

Each trial is 100 ms with random noise and a machine that slowly gets faster by `drift` percent per trial. Prints how often
the verdict's outcome check says "moved": with a true gain of 0 that is a false gain, otherwise it is power. This tests the
outcome check only (the mechanism check is a second barrier) and uses simulated timings, not a real machine.
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from aiperf import verdict  # noqa: E402
from aiperf.state import DEFAULT_THRESHOLDS  # noqa: E402

CONTRACT = {"outcome_metric": {"direction": "lower"}}
PER_ROUND = 2


def moved(rng, gain, noise, drift, rounds, alternate):
    t, runs = 0, {"b": [], "a": []}
    if alternate:
        order = "".join(("ba" if r % 2 == 0 else "ab") for r in range(rounds))
    else:
        order = "b" * rounds + "a" * rounds
    for side in order:
        for _ in range(PER_ROUND):
            t += 1
            runs[side].append(100 * (1 - (gain / 100 if side == "a" else 0)) * (1 - drift / 100 * t) * (1 + rng.gauss(0, noise / 100)))
    docs = {k: {"outcome": {"values": v}} for k, v in runs.items()}
    if alternate:
        mean = {k: [sum(v[i:i + PER_ROUND]) / PER_ROUND for i in range(0, len(v), PER_ROUND)] for k, v in runs.items()}
        pairs = [{"before": b, "after": a} for b, a in zip(mean["b"], mean["a"])]
        for d in docs.values():
            d["rounds"] = pairs
    return verdict._outcome(CONTRACT, docs["b"], docs["a"], DEFAULT_THRESHOLDS)["moved"]


def main(n=3000):
    rng = random.Random(1)
    print(f"{'true gain %':>12}{'noise %':>9}{'drift %/trial':>15}{'one after the other':>21}{'alternating':>13}")
    for gain, noise, drift in ((0, 1, 0), (0, .3, .3), (0, .3, .5), (0, 1, .5), (3, .5, 0), (5, 1, 0), (5, 1, .3), (10, 1, .5), (10, 2, 0)):
        rate = [sum(moved(rng, gain, noise, drift, 3, alt) for _ in range(n)) / n for alt in (False, True)]
        print(f"{gain:>12}{noise:>9}{drift:>15}{rate[0]:>21.1%}{rate[1]:>13.1%}")


if __name__ == "__main__":
    main()
