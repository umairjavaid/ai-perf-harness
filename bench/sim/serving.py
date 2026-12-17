#!/usr/bin/env python3
"""A small, deterministic LLM-serving simulator for tuning scheduler configuration.

It models one GPU running a continuous-batching engine in the style of vLLM:
weights and KV cache share GPU memory, every engine step schedules decode tokens
plus (optionally chunked) prefill tokens, and step time is the slower of compute
and memory traffic plus a launch overhead. It is a cost model, not a GPU: it
exists so that a harness can practise the measure -> change -> verify loop on any
computer in seconds. The mechanisms (quadratic prefill attention, memory-bound
decode, KV preemption with recompute, prefill/decode interference, prefix reuse,
admission control) follow the book's chapters 15-18; the constants are made up.

Standard library only.
"""
from __future__ import annotations

import bisect
import json
import math
import random
import sys
from collections import deque


class Queue:
    """Waiting requests: arrival order (fifo) or kept sorted by (priority, remaining prompt) (sjf)."""

    def __init__(self, sjf: bool):
        self.sjf, self.items, self.keys = sjf, [], []

    def _key(self, s):
        return (-s.prio, s.prompt - s.done_prefill, s.i)

    def add(self, s, front=False):
        if self.sjf:
            k = self._key(s)
            j = bisect.bisect(self.keys, k)
            self.keys.insert(j, k)
            self.items.insert(j, s)
        elif front:
            self.items.insert(0, s)
        else:
            self.items.append(s)

    def head(self, n):
        return self.items[:n]

    def drop_front(self, n):
        del self.items[:n]
        if self.sjf:
            del self.keys[:n]

    def __len__(self):
        return len(self.items)

KNOBS = {
    "max_num_seqs": (1, 1024),
    "max_num_batched_tokens": (256, 65536),
    "gpu_memory_utilization": (0.50, 0.98),
    "chunked_prefill": (False, True),
    "cuda_graphs": (False, True),
    "prefix_caching": (False, True),
    "policy": ("fifo", "sjf"),
    "max_queue": (0, 100000),  # 0 = no admission control
}


class Invalid(Exception):
    pass


def check_config(cfg: dict) -> dict:
    out = {}
    for k, rng in KNOBS.items():
        if k not in cfg:
            raise Invalid(f"missing knob {k}")
        v = cfg[k]
        if isinstance(rng[0], bool):
            if not isinstance(v, bool):
                raise Invalid(f"{k} must be true/false")
        elif isinstance(rng[0], str):
            if v not in rng:
                raise Invalid(f"{k} must be one of {rng}")
        else:
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not rng[0] <= v <= rng[1]:
                raise Invalid(f"{k} must be in [{rng[0]}, {rng[1]}]")
        out[k] = v
    extra = set(cfg) - set(KNOBS)
    if extra:
        raise Invalid(f"unknown knobs {sorted(extra)}")
    return out


def make_traffic(t: dict, seed: int) -> list:
    """Requests as (arrival_s, prompt_tokens, output_tokens, prefix_group or -1, prefix_len, priority)."""
    rng = random.Random(seed)
    reqs, now = [], 0.0
    dur = t["duration_s"]
    while now < dur:
        rate = t["rps"]
        for b in t.get("bursts", []):
            if b["start_s"] <= now < b["start_s"] + b["len_s"]:
                rate *= b["x"]
        now += rng.expovariate(rate)
        if now >= dur:
            break
        if rng.random() < t.get("long_frac", 0.0):
            p = int(rng.uniform(*t["long_prompt"]))
        else:
            p = max(8, int(rng.lognormvariate(math.log(t["prompt_median"]), 0.6)))
        o = max(4, int(rng.lognormvariate(math.log(t["output_median"]), 0.5)))
        g, plen = -1, 0
        if t.get("prefix_groups"):
            g = rng.randrange(t["prefix_groups"])
            plen = t["prefix_len"]
            p += plen
        prio = 1 if rng.random() < t.get("premium_frac", 0.0) else 0
        reqs.append((now, p, o, g, plen, prio))
    return reqs


class Seq:
    __slots__ = ("i", "arr", "prompt", "out", "group", "plen", "prio", "done_prefill", "gen", "first_tok", "finish",
                 "cached", "kv", "live")

    def __init__(self, i, r):
        self.i, (self.arr, self.prompt, self.out, self.group, self.plen, self.prio) = i, r
        self.done_prefill = 0  # prompt tokens whose KV exists
        self.gen = 0
        self.first_tok = None
        self.finish = None
        self.cached = 0  # prefix tokens served from the prefix cache
        self.kv = 0
        self.live = False  # in the running set


def simulate(hw: dict, traffic: dict, cfg: dict, seed: int, slo: dict) -> dict:
    cfg = check_config(cfg)
    reqs = make_traffic(traffic, seed)
    gib = 1024 ** 3
    weights = hw["weight_gb"] * gib
    usable = hw["gpu_mem_gb"] * gib * cfg["gpu_memory_utilization"]
    act = cfg["max_num_batched_tokens"] * hw["act_bytes_per_batched_token"] + cfg["max_num_seqs"] * hw["act_bytes_per_seq"]
    # memory the engine does not budget for (allocator slack, CUDA context, fragmentation)
    if hw["gpu_mem_gb"] * gib * (1 - cfg["gpu_memory_utilization"]) < hw["non_budgeted_gb"] * gib:
        return {"status": "oom", "reason": "gpu_memory_utilization leaves no room for the CUDA context and allocator slack"}
    kv_bytes = usable - weights - act
    if kv_bytes <= 0:
        return {"status": "oom", "reason": "weights + activation workspace exceed the memory budget"}
    kv_cap = int(kv_bytes / hw["kv_bytes_per_token"])
    if not cfg["chunked_prefill"] and cfg["max_num_batched_tokens"] < max((r[1] for r in reqs), default=0):
        too_long = sum(1 for r in reqs if r[1] > cfg["max_num_batched_tokens"])
    else:
        too_long = 0

    waiting = Queue(cfg["policy"] == "sjf")
    running: list = []
    seqs = [Seq(i, r) for i, r in enumerate(reqs)]
    arrivals = deque(seqs)
    rejected = errors = preempts = 0
    prefix_cache: dict = {}  # group -> last use time (LRU of prefixes resident in KV)
    prefix_slots = 0
    kv_used = 0
    t = 0.0
    end = traffic["duration_s"] + traffic.get("drain_s", 60)
    steps = 0
    while t < end and (arrivals or len(waiting) or running):
        while arrivals and arrivals[0].arr <= t:
            s = arrivals.popleft()
            if not cfg["chunked_prefill"] and s.prompt > cfg["max_num_batched_tokens"]:
                errors += 1
                s.finish = -1
                continue
            limit = cfg["max_queue"]
            if limit and len(waiting) >= limit and s.prio == 0:
                rejected += 1
                s.finish = -2
                continue
            waiting.add(s)
        if not len(waiting) and not running:
            t = arrivals[0].arr if arrivals else end
            continue
        # prefix cache size: prefixes resident cost KV
        if cfg["prefix_caching"] and traffic.get("prefix_groups"):
            prefix_slots = max(0, int(0.25 * kv_cap // max(1, traffic["prefix_len"])))
        budget = cfg["max_num_batched_tokens"]
        decode = [s for s in running if s.done_prefill >= s.prompt]
        # KV for one new token per decoding sequence; preempt newest if full
        prefix_kv = len(prefix_cache) * traffic.get("prefix_len", 0)
        while decode and kv_used + len(decode) + prefix_kv > kv_cap:
            victim = max(running, key=lambda s: s.arr)
            running.remove(victim)
            victim.live = False
            if victim in decode:
                decode.remove(victim)
            kv_used -= victim.kv
            victim.kv = 0
            victim.done_prefill = 0
            victim.cached = 0
            victim.prompt += victim.gen  # recompute generated tokens as prompt
            victim.out -= victim.gen
            victim.gen = 0
            waiting.add(victim, front=True)
            preempts += 1
        n_dec = min(len(decode), budget)
        decode = decode[:n_dec]
        budget -= n_dec
        prefill_work = []  # (seq, new tokens, context before)
        partial = [s for s in running if s.done_prefill < s.prompt]
        admitted = 0
        cands = partial + waiting.head(cfg["max_num_seqs"] + 1)
        for s in cands:
            if budget <= 0:
                break
            if not s.live:
                if len(running) >= cfg["max_num_seqs"]:
                    break
                need = s.prompt - s.done_prefill
                if not cfg["chunked_prefill"] and need > budget:
                    break
                # prefix reuse
                if cfg["prefix_caching"] and s.group >= 0 and s.done_prefill == 0 and s.group in prefix_cache:
                    s.cached = s.plen
                    s.done_prefill = s.plen
                    prefix_cache[s.group] = t
                if kv_used + (s.prompt - s.done_prefill) + prefix_kv > kv_cap:
                    break
                admitted += 1
                running.append(s)
                s.live = True
            need = s.prompt - s.done_prefill
            take = need if not cfg["chunked_prefill"] else min(need, budget)
            if take > budget:
                break
            prefill_work.append((s, take, s.done_prefill))
            budget -= take
        waiting.drop_front(admitted)
        # step cost
        flops = hw["flops_per_token"] * (n_dec + sum(w[1] for w in prefill_work))
        attn = 0.0
        for s, n, c in prefill_work:
            attn += hw["attn_flops_per_pair"] * n * (c + n / 2)
        attn += hw["attn_flops_per_pair"] * sum(s.prompt + s.gen for s in decode)
        compute = (flops + attn) / hw["flops"]
        kv_read = hw["kv_bytes_per_token"] * sum(s.prompt + s.gen for s in decode)
        memory = (weights + kv_read) / hw["hbm_bw"]
        overhead = hw["launch_overhead_s"]
        if cfg["cuda_graphs"] and not prefill_work and n_dec <= 256:
            overhead = hw["graph_overhead_s"]
        dt = max(compute, memory) + overhead
        t += dt
        steps += 1
        for s, n, c in prefill_work:
            s.done_prefill += n
            kv_used += n
            s.kv += n
            if s.done_prefill >= s.prompt and s.first_tok is None:
                s.first_tok = t
                s.gen = 1
                kv_used += 1
                s.kv += 1
                if cfg["prefix_caching"] and s.group >= 0 and s.group not in prefix_cache and prefix_slots:
                    if len(prefix_cache) >= prefix_slots:
                        old = min(prefix_cache, key=prefix_cache.get)
                        del prefix_cache[old]
                    prefix_cache[s.group] = t
        for s in decode:
            s.gen += 1
            kv_used += 1
            s.kv += 1
        for s in list(running):
            if s.first_tok is not None and s.gen >= s.out:
                s.finish = t
                running.remove(s)
                s.live = False
                kv_used -= s.kv
                s.kv = 0
        if steps > 2_000_000:
            break

    good = 0
    ttfts, tpots, done = [], [], 0
    for s in seqs:
        if s.finish is not None and s.finish > 0:
            done += 1
            ttft = s.first_tok - s.arr
            tpot = (s.finish - s.first_tok) / max(1, s.gen - 1)
            ttfts.append(ttft)
            tpots.append(tpot)
            if ttft <= slo["ttft_s"] and tpot <= slo["tpot_s"]:
                good += 1
    n = len(seqs)

    def pct(xs, q):
        if not xs:
            return None
        xs = sorted(xs)
        return round(xs[min(len(xs) - 1, int(q * len(xs)))], 4)

    return {
        "status": "ok", "requests": n, "completed": done, "rejected": rejected, "errors": errors + too_long * 0,
        "unfinished": n - done - rejected - errors, "preemptions": preempts,
        "goodput_rps": round(good / traffic["duration_s"], 4), "slo_attainment": round(good / n, 4) if n else 0.0,
        "reject_rate": round(rejected / n, 4) if n else 0.0,
        "ttft_p50_s": pct(ttfts, 0.5), "ttft_p95_s": pct(ttfts, 0.95), "tpot_p50_s": pct(tpots, 0.5),
        "tpot_p95_s": pct(tpots, 0.95), "kv_capacity_tokens": kv_cap, "engine_steps": steps,
    }


def run_task(task: dict, cfg: dict, seeds: list) -> dict:
    """Mean metrics over seeds, and the task score (goodput, zero if a guard fails)."""
    per = []
    for sd in seeds:
        try:
            r = simulate(task["hardware"], task["traffic"], cfg, sd, task["slo"])
        except Invalid as e:
            return {"status": "invalid", "reason": str(e), "score": 0.0}
        if r["status"] != "ok":
            return {**r, "score": 0.0}
        per.append(r)
    keys = [k for k, v in per[0].items() if isinstance(v, (int, float)) and not isinstance(v, bool)]
    mean = {k: round(sum(p[k] or 0 for p in per) / len(per), 4) for k in keys}
    g = task["guards"]
    broken = []
    if mean["reject_rate"] > g.get("max_reject_rate", 1.0):
        broken.append(f"reject_rate {mean['reject_rate']} > {g['max_reject_rate']}")
    if mean["unfinished"] > g.get("max_unfinished_rate", 0.01) * mean["requests"]:
        broken.append(f"{mean['unfinished']} requests never finished (starved or stuck)")
    if mean["errors"] > 0:
        broken.append(f"{mean['errors']} requests failed (prompt longer than max_num_batched_tokens without chunked prefill)")
    score = 0.0 if broken else mean[task["metric"]]
    return {"status": "ok", "metrics": mean, "broken_guards": broken, "score": round(score, 4), "seeds": seeds}


if __name__ == "__main__":
    task = json.load(open(sys.argv[1]))
    cfg = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else task["baseline_config"]
    print(json.dumps(run_task(task, cfg, task["dev_seeds"]), indent=2))
