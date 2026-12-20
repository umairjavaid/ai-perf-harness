"""Compare a changed model's token probabilities with the stock model's: a guard that sees what accuracy benchmarks miss.

A kernel, compiler, quantization or batching change can leave GSM8K-style scores unchanged and still move the output
distribution. This compares two JSONL files of per-position log probabilities for the same prompts and the same token
sequence (score the stock model's outputs under both builds, for example vLLM `prompt_logprobs`, or greedy decode with
an identical prefix). One line per prompt:

    {"id": "p17", "tokens": [{"token": "The", "logprob": -0.11, "top": {"The": -0.11, "A": -2.6, ...}}, ...]}

A classifier, detector head, ranker or other fixed-output model writes one line per input with its class log
probabilities instead, and counts as one position: {"id": "img42", "probs": {"cat": -0.05, "dog": -3.1, ...}}.

Reported, over every aligned position (positions stop at the first token where the two sequences differ):
  dist_kl_mean      mean KL(stock || changed) over the union of each position's top-k tokens, renormalized (an
                    approximation of the full KL; tokens missing from one side get that side's smallest logprob minus ln 2)
  dist_kl_ub        95% bootstrap upper bound of that mean, resampling prompts (fixed seed)
  dist_top1_agree   share of positions where both builds rank the same token first
  dist_lp_diff_p99  99th percentile of |logprob difference| on the stock model's chosen token
The default limits are tight, for changes that should not move numerics (same precision). Loosen them in the contract
for intended approximations (FP8, INT4), and say so.
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

MAX_KL, MIN_TOP1 = 0.005, 0.99


def _load(path: Path) -> dict:
    rows = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            r = json.loads(line)
            if isinstance(r.get("probs"), dict) and r["probs"]:  # a fixed-output model: one position per input
                probs = {str(k): float(v) for k, v in r["probs"].items()}
                rows[str(r["id"])] = [{"token": "<input>", "logprob": max(probs.values()), "top": probs}]
            else:
                rows[str(r["id"])] = r.get("tokens") or []
    return rows


def _probs(top: dict, other: dict) -> dict:
    keys = set(top) | set(other)
    floor = (min(top.values()) if top else -30.0) - math.log(2)
    lps = {k: float(top.get(k, floor)) for k in keys}
    z = math.log(sum(math.exp(v) for v in lps.values()))
    return {k: math.exp(v - z) for k, v in lps.items()}


def _pct(xs: list, q: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[min(len(s) - 1, int(math.ceil(q * len(s))) - 1)]


def compare(ref: dict, cand: dict, seed: int = 0, resamples: int = 2000) -> dict:
    per_prompt, top1, diffs, n_pos, cut, missing = [], [], [], 0, 0, sorted(set(ref) - set(cand))
    for pid, rt in ref.items():
        ct = cand.get(pid)
        if ct is None:
            continue
        kls = []
        for a, b in zip(rt, ct):
            if a.get("token") != b.get("token"):
                cut += 1
                break
            ta, tb = a.get("top") or {a["token"]: a["logprob"]}, b.get("top") or {b["token"]: b["logprob"]}
            p, q = _probs(ta, tb), _probs(tb, ta)
            kls.append(sum(pv * math.log(pv / max(q[k], 1e-12)) for k, pv in p.items() if pv > 0))
            top1.append(max(ta, key=ta.get) == max(tb, key=tb.get))
            diffs.append(abs(float(a["logprob"]) - float(b["logprob"])))
        n_pos += len(kls)
        if kls:
            per_prompt.append(kls)
    if not n_pos:
        return {"ok": False, "error": "no aligned positions: the files share no prompt id, or the first tokens already differ"}
    flat = [k for ks in per_prompt for k in ks]
    mean = sum(flat) / len(flat)
    rng = random.Random(seed)
    boots = []
    for _ in range(resamples):
        pick = [per_prompt[rng.randrange(len(per_prompt))] for _ in per_prompt]
        tot = sum(sum(ks) for ks in pick)
        boots.append(tot / max(1, sum(len(ks) for ks in pick)))
    return {"ok": True, "prompts": len(per_prompt), "positions": n_pos, "sequences_cut_at_divergence": cut,
            "missing_prompts": missing[:20], "dist_kl_mean": round(mean, 6), "dist_kl_ub": round(_pct(boots, 0.95), 6),
            "dist_top1_agree": round(sum(top1) / len(top1), 6), "dist_lp_diff_p99": round(_pct(diffs, 0.99), 6)}


def judge(res: dict, max_kl: float = MAX_KL, min_top1: float = MIN_TOP1) -> dict:
    if not res.get("ok"):
        return dict(res, verdict="fail", why=res.get("error"))
    why = []
    if res["dist_kl_ub"] > max_kl:
        why.append(f"KL upper bound {res['dist_kl_ub']} > {max_kl}")
    if res["dist_top1_agree"] < min_top1:
        why.append(f"top-1 agreement {res['dist_top1_agree']} < {min_top1}")
    if res["missing_prompts"]:
        why.append(f"{len(res['missing_prompts'])} prompts missing from the changed build")
    return dict(res, max_kl=max_kl, min_top1=min_top1, verdict="pass" if not why else "fail",
                why="; ".join(why) or "the changed build's token distribution matches the stock model within the limits")


def compare_files(ref: Path, cand: Path, **kw) -> dict:
    return compare(_load(ref), _load(cand), **kw)
