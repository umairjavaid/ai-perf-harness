"""Profiles the engine can vouch for: `perfctl profile` runs the profiler itself and records what it wrote.

A breakdown's `evidence_file` is only a path an agent typed. A profile run through `perfctl profile` is
registered in `.perf/profiles.jsonl` (a perfctl-owned file the hooks protect) with the iteration, the
phase (before or after the change), the command, and the SHA-256 of the file the profiler wrote. Anyone
reviewing a mission, the benchmark's process scorer included, can then check that a profile was really
taken, of what, and that the file was not edited afterwards. Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

PHASES = ("before", "after")
# Profilers perfctl can wrap itself (it builds the command line and names the output file).
WRAPPED = {"py-spy": ("txt", lambda out, rate: ["py-spy", "record", "--subprocesses", "-f", "raw", "-r", str(rate),
                                                "-o", str(out), "--"]),
           # nsys adds .nsys-rep to the name it is given; CUDA and NVTX traces are what the kernel/copy tables need
           "nsys": ("nsys-rep", lambda out, rate: ["nsys", "profile", "-t", "cuda,nvtx", "--force-overwrite=true",
                                                   "-o", str(out.with_suffix(""))])}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def top_path(path: Path) -> Path:
    """Where a profile's readable table is written: next to it, as <name>.top.json."""
    path = Path(path)
    for ext in (".trace.json.gz", ".json.gz"):
        if path.name.endswith(ext):
            return path.with_name(path.name[:-len(ext)] + ".top.json")
    return path.with_suffix(".top.json")


def output_path(root: Path, iteration: int, phase: str, tool: str) -> Path:
    ext = WRAPPED.get(tool, ("out",))[0]
    return root / "profiles" / f"{iteration:03d}-{phase}-{tool}.{ext}"


def pyspy_top(raw_file: Path, top: int = 400) -> dict:
    """Self and inclusive sample shares per function from py-spy's raw (collapsed stack) output."""
    self_n, incl_n, total = {}, {}, 0
    for line in raw_file.read_text(errors="replace").splitlines():
        stack, _, count = line.rpartition(" ")
        if not stack or not count.isdigit():
            continue
        n = int(count)
        total += n
        frames = [f.strip() for f in stack.split(";") if f.strip()]
        if not frames:
            continue
        self_n[frames[-1]] = self_n.get(frames[-1], 0) + n
        for f in set(frames):
            incl_n[f] = incl_n.get(f, 0) + n
    share = lambda d: [{"frame": k, "share": round(v / total, 4)} for k, v in sorted(d.items(), key=lambda kv: -kv[1])[:top]]
    return {"samples": total, "self": share(self_n) if total else [], "inclusive": share(incl_n) if total else []}


def shares(top: dict, scale: float = 1.0, floor: float = 0.01, most: int = 12) -> list[dict]:
    """Rows of a profile table as breakdown shares: lines of one function are added up, small rows are left out."""
    total: dict = {}
    for r in top.get("self") or []:
        name = re.sub(r":\d+\)$", ")", r["frame"])
        total[name] = total.get(name, 0) + float(r["share"]) * scale
    ranked = sorted(total.items(), key=lambda kv: -kv[1])[:most]
    return [{"name": k, "share": round(v, 4)} for k, v in ranked if v >= floor]


def callgrind_top(annotate_file: Path, top: int = 400) -> dict:
    """Instruction (Ir) counts and shares per function from callgrind_annotate text output.

    "samples" is the program's total Ir. Rows go under "inclusive" when the file was annotated with
    --inclusive=yes (some function other than the totals holds ~all instructions), else under "self"."""
    import re
    rows, total = [], 0
    for line in annotate_file.read_text(errors="replace").splitlines():
        mt = re.match(r"^\s*([\d,]+)\s+\(\s*[\d.]+%\)\s+(.+?)\s*$", line)
        if not mt:
            continue
        ir, frame = int(mt.group(1).replace(",", "")), mt.group(2)
        if frame == "PROGRAM TOTALS":
            total = ir
        else:
            rows.append((frame, ir))
    if not total:
        return {"samples": 0, "unit": "Ir", "self": [], "inclusive": []}
    kind = "inclusive" if any(ir >= 0.99 * total for _, ir in rows) else "self"
    best = {}
    for frame, ir in rows:
        best[frame] = max(ir, best.get(frame, 0))
    ranked = [{"frame": k, "share": round(v / total, 4), "ir": v}
              for k, v in sorted(best.items(), key=lambda kv: -kv[1])[:top]]
    other = "self" if kind == "inclusive" else "inclusive"
    return {"samples": total, "unit": "Ir", kind: ranked, other: []}


def _ranked(totals: dict, top: int) -> list:
    total = sum(totals.values())
    return [{"frame": k, "share": round(v / total, 4), "ns": int(v)}
            for k, v in sorted(totals.items(), key=lambda kv: -kv[1])[:top]] if total else []


def _table(kernels: dict, memcpy: dict | None = None, api: dict | None = None, top: int = 400) -> dict:
    """GPU time per kernel ("self"), per copy kind ("memcpy") and per CUDA API call ("cuda_api"), in ns.
    "samples" is the total kernel time."""
    return {"samples": int(sum(kernels.values())), "unit": "ns", "self": _ranked(kernels, top), "inclusive": [],
            "memcpy": _ranked(memcpy or {}, top), "cuda_api": _ranked(api or {}, top),
            "memcpy_ns": int(sum((memcpy or {}).values())), "cuda_api_ns": int(sum((api or {}).values()))}


def _csv_totals(text: str) -> tuple[dict, str]:
    """(name -> total ns, table kind) from one `nsys stats --format csv` report."""
    import csv
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if "Total Time (ns)" in l and ("Name" in l or "Operation" in l)), None)
    totals, kind = {}, "kernels"
    if start is None:
        return totals, kind
    if "Operation" in lines[start] and "Name" not in lines[start]:
        kind = "memcpy"  # cuda_gpu_mem_time_sum
    elif "Num Calls" in lines[start]:
        kind = "cuda_api"  # cuda_api_sum (kernel tables count "Instances")
    for r in csv.DictReader(lines[start:]):
        try:
            ns = float((r.get("Total Time (ns)") or "").replace(",", ""))
        except ValueError:
            continue
        name = (r.get("Name") or r.get("Operation") or "").strip()
        totals[name] = totals.get(name, 0) + ns
    return totals, kind


def nsys_kernel_csv(text: str, top: int = 400) -> dict:
    """GPU time from one `nsys stats --format csv` report (cuda_gpu_kern_sum, cuda_gpu_mem_time_sum or cuda_api_sum)."""
    totals, kind = _csv_totals(text)
    return _table(totals if kind == "kernels" else {}, totals if kind == "memcpy" else None,
                  totals if kind == "cuda_api" else None, top)


def torch_trace_kernels(path: Path, top: int = 400) -> dict:
    """GPU time from a PyTorch profiler Chrome trace: kernels, memory copies and CUDA runtime calls."""
    events = _load_trace(path)
    tables = {"kernel": {}, "gpu_memcpy": {}, "gpu_memset": {}, "cuda_runtime": {}, "cuda_driver": {}}
    for e in events if isinstance(events, list) else []:
        cat = str(e.get("cat", "")).lower() if isinstance(e, dict) else ""
        if cat in tables and e.get("ph") == "X":
            name = e.get("name", "?")
            tables[cat][name] = tables[cat].get(name, 0) + float(e.get("dur", 0)) * 1000.0
    def combine(*groups):
        result = {}
        for group in groups:
            for name, value in group.items():
                result[name] = result.get(name, 0) + value
        return result

    return _table(tables["kernel"], combine(tables["gpu_memcpy"], tables["gpu_memset"]),
                  combine(tables["cuda_runtime"], tables["cuda_driver"]), top)


# Device op names that move data rather than compute, on TPU (XLA) traces.
XLA_COPY = ("copy-start", "copy-done", "copy.", "infeed", "outfeed", "transfer", "host-to-device", "device-to-host")


def _load_trace(path: Path):
    import gzip
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    doc = json.loads(raw.decode("utf-8", errors="replace"))
    return doc.get("traceEvents", doc) if isinstance(doc, dict) else doc


def is_xla_trace(events) -> bool:
    return any(isinstance(e, dict) and e.get("ph") == "M" and e.get("name") == "process_name"
               and "/device:tpu" in str((e.get("args") or {}).get("name", "")).lower() for e in events or [])


def xla_trace_top(path: Path, top: int = 400) -> dict:
    """Device time from a JAX profiler / XProf Chrome trace (*.trace.json.gz): XLA ops on the TPU ("self"), data
    movement on the device ("memcpy") and host-side runtime events such as dispatch and compile ("cuda_api" slot).
    Same table shape as the GPU tables, so `perfctl mechanism --kernel-ms` and ALL KERNELS work on it."""
    events = _load_trace(path) if isinstance(path, Path) else path
    procs = {}
    for e in events if isinstance(events, list) else []:
        if isinstance(e, dict) and e.get("ph") == "M" and e.get("name") == "process_name":
            procs[e.get("pid")] = str((e.get("args") or {}).get("name", ""))
    device = {pid for pid, n in procs.items() if "/device:tpu" in n.lower()}
    host = {pid for pid, n in procs.items() if "/host:" in n.lower()}
    ops, copies, runtime = {}, {}, {}
    for e in events if isinstance(events, list) else []:
        if not isinstance(e, dict) or e.get("ph") != "X":
            continue
        name, ns = str(e.get("name", "?")), float(e.get("dur", 0)) * 1000.0
        if e.get("pid") in device:
            bucket = copies if any(k in name.lower() for k in XLA_COPY) else ops
            bucket[name] = bucket.get(name, 0) + ns
        elif e.get("pid") in host and any(k in name for k in ("Pjit", "Execute", "Compile", "Transfer", "jit_", "BlockUntilReady")):
            runtime[name] = runtime.get(name, 0) + ns
    t = _table(ops, copies, runtime, top)
    t["device"] = "tpu"
    return t


def _xla_duration_ms(text: str) -> float | None:
    """'01m02s553ms521.372us' -> milliseconds; None when the accumulator is not a duration (bytes, counts)."""
    parts = re.findall(r"([\d.]+)(h|m(?!s)|s|ms|us|ns)", text.strip())
    if not parts or "".join(a + b for a, b in parts) != text.strip().replace(" ", ""):
        return None
    scale = {"h": 3.6e6, "m": 6e4, "s": 1e3, "ms": 1.0, "us": 1e-3, "ns": 1e-6}
    return round(sum(float(a) * scale[b] for a, b in parts), 3)


def torch_xla_metrics_top(path, top: int = 400) -> dict:
    """Counts from a PyTorch/XLA metrics report (torch_xla.debug.metrics.metrics_report()). Rows are metrics (count =
    TotalSamples, e.g. CompileTime = number of compilations) and counters (count = Value, e.g. aten::nonzero = ops
    that fell back to the CPU). `perfctl mechanism --count --frame CompileTime` turns one into a mechanism metric."""
    text = path.read_text(errors="replace") if isinstance(path, Path) else str(path)
    rows, metrics, cur, kind = {}, {}, None, None
    for line in text.splitlines():
        m = re.match(r"^(Metric|Counter):\s*(\S+)", line.strip())
        if m:
            kind, cur = m.group(1).lower(), m.group(2)
            if kind == "metric":
                metrics[cur] = {}
            continue
        kv = re.match(r"^\s+(TotalSamples|Value|Accumulator):\s*(.+)$", line)
        if cur and kv:
            key, val = kv.group(1), kv.group(2).strip()
            if key in ("TotalSamples", "Value"):
                try:
                    rows[cur] = {"frame": cur, "kind": kind, "count": int(float(val))}
                except ValueError:
                    pass
            elif kind == "metric":
                metrics[cur]["accumulator"] = val
                ms = _xla_duration_ms(val)
                if ms is not None:
                    metrics[cur]["accumulator_ms"] = ms
    total = sum(r["count"] for r in rows.values()) or 1
    ranked = sorted(rows.values(), key=lambda r: -r["count"])[:top]
    for r in ranked:
        r["share"] = round(r["count"] / total, 4)
    compiles = (rows.get("CompileTime") or {}).get("count", 0)
    fallbacks = sum(r["count"] for r in rows.values() if r["kind"] == "counter" and r["frame"].startswith("aten::"))
    return {"samples": total, "unit": "count", "self": ranked, "inclusive": [], "memcpy": [], "cuda_api": [], "memcpy_ns": 0,
            "cuda_api_ns": 0, "metrics": metrics, "compiles": compiles, "cpu_fallback_ops": fallbacks, "device": "tpu"}


def rocprof_stats_csv(text: str, top: int = 400) -> dict:
    """GPU time per kernel from rocprof's results.stats.csv or rocprofv3's kernel_stats.csv (Name, TotalDurationNs)."""
    import csv
    import io
    totals = {}
    for r in csv.DictReader(io.StringIO(text or "")):
        name = (r.get("Name") or r.get("KernelName") or "").strip().strip('"')
        try:
            ns = float(r.get("TotalDurationNs") or r.get("TotalDuration") or "")
        except ValueError:
            continue
        totals[name] = totals.get(name, 0) + ns
    return _table(totals, top=top)


def trtexec_profile_top(path, top: int = 400) -> dict:
    """Time per layer from `trtexec --exportProfile=profile.json` (a list whose first item is {"count": N})."""
    doc = json.loads(path.read_text(errors="replace")) if isinstance(path, Path) else path
    count = next((d.get("count") for d in doc if isinstance(d, dict) and "count" in d), 1) or 1
    layers = {}
    for d in doc:
        if isinstance(d, dict) and "name" in d:
            ms = d.get("averageMs", (d.get("timeMs") or 0) / count)
            layers[d["name"]] = layers.get(d["name"], 0) + float(ms) * 1e6
    t = _table(layers, top=top)
    t["per"] = "inference"
    return t


def tflite_op_profile_top(path, top: int = 400) -> dict:
    """Average time per operator type from TFLite benchmark_model --enable_op_profiling=true output."""
    text = path.read_text(errors="replace") if isinstance(path, Path) else str(path)
    block = text.split("Summary by node type", 1)
    rows = {}
    for line in (block[1] if len(block) > 1 else "").splitlines():
        m = re.match(r"^\s*([A-Za-z_][\w\-]*)\s+(\d+)\s+([\d.]+)\s+([\d.]+)%", line)
        if m:
            rows[m.group(1)] = float(m.group(3)) * 1e6  # avg ms per inference -> ns
        elif rows and line.strip().startswith("="):
            break
    t = _table(rows, top=top)
    t["per"] = "inference"
    return t


def gpu_kernel_top(path: Path) -> dict | None:
    """GPU time table for a registered GPU profile: an nsys report (read with `nsys stats`: kernels, copies and
    CUDA API calls), one CSV report exported from it, or a PyTorch profiler trace. None when nothing is readable."""
    import shutil
    import subprocess
    if path.suffix == ".nsys-rep" or path.name.endswith(".qdrep"):
        if not shutil.which("nsys"):
            return None
        got = {}
        for report in ("cuda_gpu_kern_sum", "cuda_gpu_mem_time_sum", "cuda_api_sum"):
            r = subprocess.run(["nsys", "stats", "--report", report, "--format", "csv", "--output", "-", str(path)],
                               capture_output=True, text=True, timeout=600)
            got[report] = _csv_totals(r.stdout)[0]
        top = _table(got["cuda_gpu_kern_sum"], got["cuda_gpu_mem_time_sum"], got["cuda_api_sum"])
    elif path.suffix == ".json" or path.name.endswith((".json.gz", ".trace.json.gz")):
        try:
            events = _load_trace(path)
            top = xla_trace_top(events) if is_xla_trace(events) else torch_trace_kernels(path)
        except (ValueError, OSError):
            return None
    else:
        top = nsys_kernel_csv(path.read_text(errors="replace"))
    return top if (top["samples"] or top["memcpy_ns"] or top["cuda_api_ns"]) else None


def registered(root: Path) -> list[dict]:
    p = root / "profiles.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def verify(root: Path, entry: dict) -> str | None:
    """Why a registered profile can no longer be trusted, or None."""
    f = root / entry["file"]
    if not f.is_file():
        return f"{entry['file']} is missing"
    if sha256(f) != entry["sha256"]:
        return f"{entry['file']} changed after perfctl recorded it"
    return None


def find(root: Path, iteration: int, phase: str) -> list[dict]:
    """Registered, unaltered profiles for one iteration and phase."""
    return [e for e in registered(root) if e.get("iteration") == iteration and e.get("phase") == phase
            and e.get("ok") and verify(root, e) is None]
