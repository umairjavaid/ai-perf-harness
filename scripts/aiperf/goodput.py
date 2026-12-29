"""The share of a run in which the GPU works, and what runs while it waits, from a profiler's own file (D-040).

Reads a trace of the PyTorch profiler (`export_chrome_trace`, .json or .json.gz) or an Nsight Systems export (`nsys export --type sqlite`). Utilization from nvidia-smi is no
substitute: it counts a moment as busy when any kernel runs, sampled a few times a second. A working GPU is not a fast one either: a kernel can wait for memory itself."""
from __future__ import annotations

import bisect
import gzip
import json
import re
import sqlite3
from pathlib import Path

LARGEST = 400 * 2 ** 20
NOTE = "The base is the time from the first to the last event in the trace, without the start-up and shutdown of the program. The GPU working all the time does not show that nothing can be gained: its kernels may be slow, too many or not needed"
KERNELS, COPIES, HOST = {"kernel", "concurrent_kernel"}, {"gpu_memcpy", "gpu_memset"}, {"cpu_op", "user_annotation", "python_function", "cuda_runtime"}


def union(spans: list) -> list:
    out: list = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        elif b > a:
            out.append([a, b])
    return out


def length(spans: list) -> float:
    return sum(b - a for a, b in spans)


def gaps(spans: list, start: float, end: float) -> list:
    out, at = [], start
    for a, b in spans:
        if a > at:
            out.append([at, min(a, end)])
        at = max(at, b)
    return [g for g in [*out, [at, end]] if g[1] > g[0]]


def inside(a: float, b: float, places: list, starts: list) -> list:
    """The parts of a..b that lie in the sorted places."""
    k, out = max(bisect.bisect_right(starts, a) - 1, 0), []
    while k < len(places) and places[k][0] < b:
        lo, hi = max(a, places[k][0]), min(b, places[k][1])
        if hi > lo:
            out.append([lo, hi])
        k += 1
    return out


def pytorch(path: Path) -> tuple[dict, dict, list, dict]:
    """({gpu: kernel spans}, {gpu: copy spans}, [(name, start, end)] of the host, {kernel: its time}), in microseconds."""
    with (gzip.open if path.suffix == ".gz" else open)(path, "rt", encoding="utf-8", errors="replace") as f:
        doc = json.load(f)
    kernels, copies, host, by_name = {}, {}, [], {}
    for e in (doc.get("traceEvents") if isinstance(doc, dict) else doc) or []:
        if not isinstance(e, dict) or e.get("ph") != "X" or not isinstance(e.get("dur"), (int, float)):
            continue
        cat, a = str(e.get("cat") or "").lower(), float(e["ts"])
        b = a + e["dur"]
        if cat in KERNELS or cat in COPIES:
            (kernels if cat in KERNELS else copies).setdefault((e.get("args") or {}).get("device", e.get("pid")), []).append([a, b])
            if cat in KERNELS:
                by_name[str(e.get("name"))] = by_name.get(str(e.get("name")), 0) + e["dur"]
        elif cat in HOST:
            host.append((str(e.get("name")), a, b))
    return kernels, copies, host, by_name


def nsight(path: Path) -> tuple[dict, dict, list, dict]:
    """The same from an Nsight Systems export, in nanoseconds."""
    db = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        have = {r[0] for r in db.execute("select name from sqlite_master where type in ('table', 'view')")}
        text = dict(db.execute("select id, value from StringIds")) if "StringIds" in have else {}
        kernels, copies, host, by_name = {}, {}, [], {}
        if "CUPTI_ACTIVITY_KIND_KERNEL" in have and "shortName" in {r[1] for r in db.execute("pragma table_info(CUPTI_ACTIVITY_KIND_KERNEL)")}:
            by_name = {str(text.get(k, k)): t for k, t in db.execute("select shortName, sum(end - start) from CUPTI_ACTIVITY_KIND_KERNEL group by shortName")}
        for table, into in (("CUPTI_ACTIVITY_KIND_KERNEL", kernels), ("CUPTI_ACTIVITY_KIND_MEMCPY", copies), ("CUPTI_ACTIVITY_KIND_MEMSET", copies)):
            for gpu, a, b in db.execute(f"select deviceId, start, end from {table}") if table in have else ():
                into.setdefault(gpu, []).append([a, b])
        for table in ("CUPTI_ACTIVITY_KIND_RUNTIME", "OSRT_API"):
            host += [(str(text.get(k, k)), a, b) for k, a, b in db.execute(f"select nameId, start, end from {table} where end is not null")] if table in have else []
        if "NVTX_EVENTS" in have:
            ids = "textId" in {r[1] for r in db.execute("pragma table_info(NVTX_EVENTS)")}
            host += [(str(t or text.get(k) or "range"), a, b) for t, k, a, b in db.execute(f"select text, {'textId' if ids else 'null'}, start, end from NVTX_EVENTS where end is not null")]
        return kernels, copies, host, by_name
    finally:
        db.close()


def read(path: Path) -> dict:
    """The shares, in percent of the time between the first and the last event in the trace. ValueError says why there are none."""
    if not path.is_file():
        raise ValueError(f"{path} is no file")
    if path.suffix == ".nsys-rep":
        raise ValueError(f"export it first: nsys export --type sqlite --output {path.with_suffix('.sqlite').name} {path.name}")
    if path.stat().st_size > LARGEST:
        raise ValueError(f"{path.name} is larger than {LARGEST // 2 ** 20} MB: profile fewer steps")
    with open(path, "rb") as f:
        lite = f.read(15) == b"SQLite format 3"
    try:
        kernels, copies, host, by_name = (nsight if lite else pytorch)(path)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, EOFError, sqlite3.Error) as e:
        raise ValueError(f"{path.name} is neither a PyTorch trace nor an Nsight Systems export in sqlite form ({str(e)[:120]})") from None
    if not kernels:
        raise ValueError("no GPU kernel is in this file. Either nothing ran on a GPU, or the profiler could not record it (PyTorch: ProfilerActivity.CUDA; the CUPTI library has to load)")
    every = [s for x in (kernels, copies) for v in x.values() for s in v] + [[a, b] for _, a, b in host]
    start, end = min(s[0] for s in every), max(s[1] for s in every)
    whole, work, copy, waits = end - start, [], [], []
    for gpu in kernels:
        k = union(kernels[gpu])
        both = union(k + copies.get(gpu, []))
        work.append(100 * length(k) / whole)
        copy.append(100 * (length(both) - length(k)) / whole)
        waits.append(gaps(both, start, end))
    mean = lambda v: round(sum(v) / len(v), 2)  # noqa: E731
    idle = waits[work.index(min(work))]  # of the GPU that works least
    starts, by = [g[0] for g in idle], {}
    for name, a, b in host:
        if not name.startswith("ProfilerStep"):
            by.setdefault(name[:100], []).extend(inside(a, b, idle, starts))
    while_ = sorted(((n, 100 * length(union(v)) / whole) for n, v in by.items() if v), key=lambda x: -x[1])[:8]
    return {"gpu_working_share_pct": mean(work), "gpu_copy_share_pct": mean(copy), "gpu_idle_share_pct": round(max(100 - mean(work) - mean(copy), 0), 2), "seconds": round(whole / (1e9 if lite else 1e6), 6), "gpus": len(work),
            **({"least_working_gpu_pct": round(min(work), 2)} if len(work) > 1 else {}), "host_while_the_gpu_waits": [{"name": n, "share_pct": round(s, 2)} for n, s in while_ if s >= 0.5],
            "kernels": [{"name": n[:100], "seconds": float(f"{t / (1e9 if lite else 1e6):.4g}")} for n, t in sorted(by_name.items(), key=lambda x: -x[1])[:8]],
            "from": "Nsight Systems" if lite else "PyTorch profiler", "note": NOTE}


def text(doc: dict) -> str:
    L = [f"gpu_working_share_pct={doc['gpu_working_share_pct']}", f"gpu_copy_share_pct={doc['gpu_copy_share_pct']}", f"gpu_idle_share_pct={doc['gpu_idle_share_pct']}"]
    L.append(f"Of the {doc['seconds']:.3g} s from the first to the last event in the trace, {doc['gpus']} GPU(s), read from the {doc['from']}. On the host while the GPU waits (names overlap):" if doc["host_while_the_gpu_waits"] else f"Of the {doc['seconds']:.3g} s from the first to the last event in the trace. The file names nothing on the host for the time in which the GPU waits.")
    L += [f"  {x['share_pct']}% {x['name']}" for x in doc["host_while_the_gpu_waits"]]
    if doc.get("kernels"):
        L += ["Largest kernels, time on the GPU:", *[f"{re.sub(r'[^A-Za-z0-9_]+', '_', x['name']).strip('_')}: {x['seconds']:.4g} s" for x in doc["kernels"]]]
    return "\n".join([*L, doc["note"] + "."])
