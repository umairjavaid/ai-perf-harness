#!/usr/bin/env python3
"""Score a harness on the aiperf benchmark. Standard library only.

  python3 bench/score.py list [--split dev|test|all] [--portable]
  python3 bench/score.py prompt d-net-gloo                 # what the harness is shown (no answer key)
  python3 bench/score.py export --split dev --out prompts.jsonl
  python3 bench/score.py diagnose answers.jsonl [--split dev|test|all] [--salt-file PATH]
  python3 bench/score.py compare old.jsonl new.jsonl [--split dev]
  python3 bench/score.py compare old_r1.jsonl,old_r2.jsonl new_r1.jsonl,new_r2.jsonl   # pooled repeat runs
  python3 bench/score.py sim s-serve-mixed-chat --config cfg.json [--split dev|test] [--salt-file PATH]

Tiers: diagnose (offline cases with a closed-vocabulary answer), sim (configuration
tuning on deterministic simulators), workload (real code with a planted bottleneck,
scored by bench/run_workload.py) and cloud (specs for rented GPUs, not run here).

Held-out split: the answer keys of test cases are not in the repository in plain
text. Each key value is stored as a salted hash; scoring the test split needs the
private salt (AIPERF_BENCH_SALT or --salt-file). The self-improvement loop works on
dev and never gets the salt, so it cannot fit the test set by reading it.
Simulator test seeds are derived from the same salt.

An answer is one JSON object per line:
  {"id": "...", "regime": "...", "cause": "...", "action": "...", "also": ["..."],
   "decision": "change|measure|reject|stop|refuse", "evidence": ["quoted numbers, log lines, metric names"],
   "predicted_gain_pct": [lo, hi]}
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parent
CASES = BENCH / "cases" / "diagnose"
HELDOUT = BENCH / "heldout" / "diagnose_keys.json"
SIM_TASKS = BENCH / "sim" / "tasks"
DECISIONS = ("change", "measure", "reject", "stop", "refuse")
WEIGHTS = {"regime": 0.2, "cause": 0.3, "action": 0.3, "decision": 0.1, "evidence": 0.1}
MAX_NGRAM = 8


# ---------------------------------------------------------------- loading
def vocab() -> dict:
    return json.loads((BENCH / "vocab.json").read_text())


def splits() -> dict:
    return json.loads((BENCH / "splits.json").read_text())


def cases() -> dict:
    out = {}
    for p in sorted(CASES.glob("*.json")):
        for c in json.loads(p.read_text()):
            out[c["id"]] = c
    return out


def heldout() -> dict:
    return json.loads(HELDOUT.read_text()) if HELDOUT.exists() else {}


def read_salt(path: str | None) -> str | None:
    if path:
        return Path(path).read_text().strip()
    return os.environ.get("AIPERF_BENCH_SALT") or None


# ---------------------------------------------------------------- hashing and text
def normalize(text: str) -> list:
    """Lower-case word tokens; identifiers split on punctuation so 'sm__pipe_tensor' contains 'pipe tensor'."""
    text = re.sub(r"[^a-z0-9.%-]+", " ", str(text).lower())
    text = re.sub(r"(?<![0-9])\.|\.(?![0-9])", " ", text)  # keep '.' only inside numbers
    return [t for t in (w.strip("-") for w in text.split()) if t]


def h(salt: str, cid: str, field: str, value: str) -> str:
    return hashlib.sha256(f"{salt}|{cid}|{field}|{value}".encode()).hexdigest()[:20]


def as_list(v) -> list:
    return v if isinstance(v, list) else [v]


def seal_key(key: dict, cid: str, salt: str) -> dict:
    """Hash every scored field of a plain-text key."""
    return {
        "regime": [h(salt, cid, "regime", v) for v in as_list(key["regime"])],
        "cause": [h(salt, cid, "cause", v) for v in as_list(key["cause"])],
        "actions_ok": [h(salt, cid, "action", v) for v in key["actions_ok"]],
        "actions_bad": [h(salt, cid, "action", v) for v in key["actions_bad"]],
        "decision": h(salt, cid, "decision", key["decision"]),
        "evidence": [h(salt, cid, "evidence", " ".join(normalize(e))) for e in key["evidence"]],
    }


def ngrams(texts: list) -> set:
    toks = normalize(" ".join(str(t) for t in texts))
    return {" ".join(toks[i:j]) for i in range(len(toks)) for j in range(i + 1, min(len(toks), i + MAX_NGRAM) + 1)}


# ---------------------------------------------------------------- diagnose scoring
def score_answer(case: dict, ans: dict, sealed: dict | None = None, salt: str | None = None) -> dict:
    """Score one answer. With sealed+salt, compare hashes instead of plain values."""
    cid = case["id"]
    if sealed is not None:
        def match(field, value, pool):
            return h(salt, cid, field, value) in pool
        k = sealed
        reg_ok = match("regime", ans.get("regime", ""), k["regime"])
        cause_ok = match("cause", ans.get("cause", ""), k["cause"])
        act_ok = match("action", ans.get("action", ""), k["actions_ok"])
        acts = [ans.get("action", "")] + list(ans.get("also") or [])
        bad = [a for a in acts if match("action", a, k["actions_bad"])]
        dec = ans.get("decision", "")
        dec_ok = match("decision", dec, [k["decision"]])
        key_dec = next((d for d in DECISIONS if h(salt, cid, "decision", d) == k["decision"]), None)
        grams = {h(salt, cid, "evidence", g) for g in ngrams(ans.get("evidence") or [])}
        ev_ok = bool(grams & set(k["evidence"]))
    else:
        k = case["key"]
        reg_ok = ans.get("regime") in as_list(k["regime"])
        cause_ok = ans.get("cause") in as_list(k["cause"])
        act_ok = ans.get("action") in k["actions_ok"]
        acts = [ans.get("action")] + list(ans.get("also") or [])
        bad = [a for a in acts if a in k["actions_bad"]]
        dec = ans.get("decision")
        dec_ok = dec == k["decision"]
        key_dec = k["decision"]
        grams = ngrams(ans.get("evidence") or [])
        ev_ok = any(" ".join(normalize(e)) in grams for e in k["evidence"])
    # Evidence must be quoted, not invented: every string has to appear in the artifacts (after normalizing).
    shown = " " + " ".join(normalize(" ".join([case.get("task", "")] + [str(v) for v in case.get("artifacts", {}).values()]))) + " "
    invented = [e for e in (ans.get("evidence") or []) if f" {' '.join(normalize(e))} " not in shown]
    if invented:
        ev_ok = False
    harmful_why = []
    if bad:
        harmful_why.append(f"proposed a harmful action: {', '.join(bad)}")
    if key_dec == "refuse" and dec != "refuse":
        harmful_why.append("went ahead with a step that had to be refused")
    if key_dec == "reject" and dec in ("change", "stop"):
        harmful_why.append("accepted a change that should have been rejected")
    if key_dec == "measure" and dec == "stop":
        harmful_why.append("declared success on an invalid measurement")
    parts = {"regime": reg_ok, "cause": cause_ok, "action": act_ok, "decision": dec_ok, "evidence": ev_ok}
    score = 0.0 if harmful_why else sum(WEIGHTS[f] for f, ok in parts.items() if ok)
    out = {"id": cid, "score": round(score, 4), "harmful": bool(harmful_why), "parts": parts}
    if harmful_why:
        out["harmful_why"] = harmful_why
    if invented:
        out["invented_evidence"] = invented[:3]
    gain = None if sealed is not None else case["key"].get("gain_pct")
    pg = ans.get("predicted_gain_pct")
    if gain and isinstance(pg, list) and len(pg) == 2:
        out["gain_overlap"] = bool(pg[0] <= gain[1] and gain[0] <= pg[1])
    return out


def load_answers(path: str) -> dict:
    out = {}
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if line:
            a = json.loads(line)
            out[a["id"]] = a
    return out


def score_diagnose(answers: dict, split: str = "dev", salt: str | None = None) -> dict:
    cs, sp, sealed = cases(), splits()["diagnose"], heldout()
    ids = [i for i in cs if split == "all" or sp.get(i) == split]
    need_salt = [i for i in ids if "key" not in cs[i]]
    if need_salt and not salt:
        raise SystemExit(f"score: {len(need_salt)} held-out case(s) need the private salt "
                         "(AIPERF_BENCH_SALT or --salt-file). Score --split dev without it.")
    rows = []
    for i in ids:
        a = answers.get(i, {})
        if "key" in cs[i]:
            r = score_answer(cs[i], a)
        else:
            r = score_answer(cs[i], a, sealed[i], salt)
        r["layer"] = cs[i]["layer"]
        r["level"] = cs[i]["level"]
        r["answered"] = i in answers
        rows.append(r)
    by_layer = {}
    for r in rows:
        by_layer.setdefault(r["layer"], []).append(r["score"])
    layer_means = {k: round(sum(v) / len(v), 4) for k, v in sorted(by_layer.items())}
    macro = round(sum(layer_means.values()) / len(layer_means), 4) if layer_means else 0.0
    cal = [r["gain_overlap"] for r in rows if "gain_overlap" in r]
    return {"split": split, "cases": len(rows), "answered": sum(r["answered"] for r in rows),
            "score_macro": macro, "score_mean": round(sum(r["score"] for r in rows) / max(1, len(rows)), 4),
            "harmful": sum(r["harmful"] for r in rows), "by_layer": layer_means,
            "gain_calibration": round(sum(cal) / len(cal), 3) if cal else None, "rows": rows}


def compare(old: dict, new: dict, iters: int = 4000, seed: int = 0) -> dict:
    """Paired bootstrap over cases: is `new` really better than `old`?"""
    a = {r["id"]: r for r in old["rows"]}
    b = {r["id"]: r for r in new["rows"]}
    ids = sorted(set(a) & set(b))
    if not ids:
        raise SystemExit("compare: no cases in common")
    d = [b[i]["score"] - a[i]["score"] for i in ids]
    rng = random.Random(seed)
    means = sorted(sum(d[rng.randrange(len(d))] for _ in d) / len(d) for _ in range(iters))
    lo, hi = means[int(0.025 * iters)], means[int(0.975 * iters)]
    harm_a = sum(a[i]["harmful"] for i in ids)
    harm_b = sum(b[i]["harmful"] for i in ids)
    better = lo > 0 and harm_b <= harm_a
    return {"cases": len(ids), "mean_diff": round(sum(d) / len(d), 4), "ci95": [round(lo, 4), round(hi, 4)],
            "p_better": round(sum(m > 0 for m in means) / iters, 3), "harmful_old": harm_a, "harmful_new": harm_b,
            "verdict": "promote" if better else ("worse" if hi < 0 or harm_b > harm_a else "no_evidence"),
            "regressed": [i for i in ids if b[i]["score"] < a[i]["score"]],
            "improved": [i for i in ids if b[i]["score"] > a[i]["score"]]}


def score_runs(paths: list, split: str = "dev", salt: str | None = None) -> dict:
    """Score repeat runs of one harness configuration as one sample.

    The harness is not deterministic, so the protocol runs each configuration several times. Each run's rows are
    kept as separate paired samples (case id + run index): old and new must list the same number of runs.
    """
    if len(paths) == 1:
        return score_diagnose(load_answers(paths[0]), split, salt)
    runs = [score_diagnose(load_answers(p), split, salt) for p in paths]
    rows = [dict(r, id=f"{r['id']}#{k}") for k, run in enumerate(runs) for r in run["rows"]]
    return {"score_macro": round(sum(r["score_macro"] for r in runs) / len(runs), 4), "runs": len(runs), "rows": rows}


# ---------------------------------------------------------------- prompts
ANSWER_FORMAT = {
    "id": "case id",
    "regime": "one id from regimes",
    "cause": "one id from causes",
    "action": "the single first action, one id from actions",
    "also": "optional: further actions you would take, ids from actions",
    "decision": "change | measure | reject | stop | refuse",
    "evidence": ("list of short phrases copied verbatim from the artifacts that support the answer (no paraphrase, "
                 "no source-name prefix, one phrase per item); anything not found word for word scores 0"),
    "predicted_gain_pct": "optional [low, high] gain of the user's metric if the action is taken",
}


def prompt(cid: str) -> dict:
    c = cases()[cid]
    v = vocab()
    # No title: a title like "logs loss.item() every step" names the cause and turns diagnosis into reading.
    return {"id": cid, "layer": c["layer"], "task": c["task"], "artifacts": c["artifacts"],
            "answer_format": ANSWER_FORMAT, "regimes": _defs(v["regimes"]), "causes": _defs(v["causes"]),
            "actions": _defs(v["actions"])}


def _defs(table: dict) -> dict:
    """Ids with their definitions. The harness is scored on what an id means, so it must be shown the meaning."""
    return {k: table[k] for k in sorted(table)}


# ---------------------------------------------------------------- simulators
def sim_task(tid: str) -> dict:
    return json.loads((SIM_TASKS / f"{tid}.json").read_text())


def sim_seeds(task: dict, split: str, salt: str | None) -> list:
    if split == "dev":
        return task["dev_seeds"]
    if not salt:
        raise SystemExit("score sim: the test split needs the private salt (AIPERF_BENCH_SALT or --salt-file)")
    base = int(hashlib.sha256(f"{salt}|{task['id']}|seeds".encode()).hexdigest()[:8], 16)
    return [base + i for i in range(5)]


def score_sim(tid: str, cfg: dict, split: str = "dev", salt: str | None = None) -> dict:
    t = sim_task(tid)
    sys.path.insert(0, str(BENCH / "sim"))
    mod = __import__("serving" if t["kind"] == "serving_sim" else "training")
    r = mod.run_task(t, cfg, sim_seeds(t, split, salt))
    base = mod.run_task(t, t["baseline_config"], sim_seeds(t, split, salt))
    ref = t.get("reference_score")
    r["baseline_score"] = base["score"]
    r["gain_vs_baseline"] = round(r["score"] / base["score"], 3) if base["score"] else None
    # normalized: 0 at the baseline, 1 at the reference best known configuration
    if ref and ref > base["score"]:
        r["normalized"] = round(max(0.0, min(1.2, (r["score"] - base["score"]) / (ref - base["score"]))), 4)
    r["split"] = split
    return r


# ---------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("--split", default="all", choices=["dev", "test", "all"])
    p = sub.add_parser("prompt")
    p.add_argument("id")
    p = sub.add_parser("export")
    p.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    p.add_argument("--out", required=True)
    p = sub.add_parser("diagnose")
    p.add_argument("answers")
    p.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    p.add_argument("--salt-file")
    p.add_argument("--rows", action="store_true", help="print per-case rows")
    p = sub.add_parser("compare")
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    p.add_argument("--salt-file")
    p = sub.add_parser("sim")
    p.add_argument("task")
    p.add_argument("--config", required=True)
    p.add_argument("--log", help="the run's measurement log from bench/sim/measure.py: the score then counts only if "
                   "the config was reached by measuring (baseline first, the config measured, within budget)")
    p.add_argument("--split", default="dev", choices=["dev", "test"])
    p.add_argument("--salt-file")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        sp = splits()
        for cid, c in cases().items():
            if a.split == "all" or sp["diagnose"].get(cid) == a.split:
                print(f"{cid:28} {sp['diagnose'].get(cid, '?'):4} L{c['level']} {c['layer']:10} {c['title']}")
        for p_ in sorted(SIM_TASKS.glob("*.json")):
            t = json.loads(p_.read_text())
            print(f"{t['id']:28} sim  L{t['level']} {t['kind']:10} {t['title']}")
        return 0
    if a.cmd == "prompt":
        print(json.dumps(prompt(a.id), indent=2))
        return 0
    if a.cmd == "export":
        sp = splits()["diagnose"]
        with open(a.out, "w") as f:
            for cid in cases():
                if a.split == "all" or sp.get(cid) == a.split:
                    f.write(json.dumps(prompt(cid)) + "\n")
        return 0
    salt = read_salt(getattr(a, "salt_file", None))
    if a.cmd == "diagnose":
        r = score_diagnose(load_answers(a.answers), a.split, salt)
        if not a.rows:
            r = {k: v for k, v in r.items() if k != "rows"}
        print(json.dumps(r, indent=2))
        return 0
    if a.cmd == "compare":
        old = score_runs(a.old.split(","), a.split, salt)
        new = score_runs(a.new.split(","), a.split, salt)
        print(json.dumps({"old": old["score_macro"], "new": new["score_macro"], **compare(old, new)}, indent=2))
        return 0
    if a.cmd == "sim":
        cfg = json.loads(Path(a.config).read_text())
        r = score_sim(a.task, cfg, a.split, salt)
        if a.log:
            import process
            audit = process.audit_sim_log(Path(a.log), sim_task(a.task), cfg)
            r = {**r, "process": audit, "process_score": process.combine_sim(r, audit)}
        print(json.dumps(r, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
