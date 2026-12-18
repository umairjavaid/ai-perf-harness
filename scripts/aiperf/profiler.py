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
from pathlib import Path

PHASES = ("before", "after")
# Profilers perfctl can wrap itself (it builds the command line and names the output file).
WRAPPED = {"py-spy": ("txt", lambda out, rate: ["py-spy", "record", "--subprocesses", "-f", "raw", "-r", str(rate),
                                                "-o", str(out), "--"])}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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


def _kernel_rows(totals: dict, top: int) -> dict:
    total = sum(totals.values())
    if not total:
        return {"samples": 0, "unit": "ns", "self": [], "inclusive": []}
    ranked = [{"frame": k, "share": round(v / total, 4), "ns": int(v)}
              for k, v in sorted(totals.items(), key=lambda kv: -kv[1])[:top]]
    return {"samples": int(total), "unit": "ns", "self": ranked, "inclusive": []}


def nsys_kernel_csv(text: str, top: int = 400) -> dict:
    """GPU kernel time per kernel from `nsys stats --report cuda_gpu_kern_sum --format csv` output."""
    import csv
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if "Total Time (ns)" in l and "Name" in l), None)
    totals = {}
    if start is not None:
        rows = csv.DictReader(lines[start:])
        for r in rows:
            try:
                ns = float((r.get("Total Time (ns)") or "").replace(",", ""))
            except ValueError:
                continue
            name = (r.get("Name") or "").strip()
            totals[name] = totals.get(name, 0) + ns
    return _kernel_rows(totals, top)


def torch_trace_kernels(path: Path, top: int = 400) -> dict:
    """GPU kernel time per kernel from a PyTorch profiler Chrome trace (export_chrome_trace / tensorboard trace)."""
    doc = json.loads(path.read_text(errors="replace"))
    events = doc.get("traceEvents", doc) if isinstance(doc, dict) else doc
    totals = {}
    for e in events if isinstance(events, list) else []:
        if isinstance(e, dict) and e.get("ph") == "X" and str(e.get("cat", "")).lower() == "kernel":
            totals[e.get("name", "?")] = totals.get(e.get("name", "?"), 0) + float(e.get("dur", 0)) * 1000.0
    return _kernel_rows(totals, top)


def gpu_kernel_top(path: Path) -> dict | None:
    """Kernel-time table for a registered GPU profile: an nsys report (read with `nsys stats`), its CSV export,
    or a PyTorch profiler trace. None when the file holds no kernel table perfctl can read."""
    import shutil
    import subprocess
    if path.suffix == ".nsys-rep" or path.name.endswith(".qdrep"):
        if not shutil.which("nsys"):
            return None
        r = subprocess.run(["nsys", "stats", "--report", "cuda_gpu_kern_sum", "--format", "csv", "--output", "-",
                            str(path)], capture_output=True, text=True, timeout=600)
        top = nsys_kernel_csv(r.stdout)
    elif path.suffix == ".json":
        try:
            top = torch_trace_kernels(path)
        except ValueError:
            return None
    else:
        top = nsys_kernel_csv(path.read_text(errors="replace"))
    return top if top["samples"] else None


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
