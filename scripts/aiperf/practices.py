"""The working practices of the book's key takeaways that the sixteen steps do not cover (D-041, spec/practices.json).

For each job code decides which of them apply and whether the record shows them, from what was printed, changed and said. None names a fix, none refuses a step, and what cannot be known is
`missing` or `not_measured`, with the reason. What applies is found by words, so a line of Claude's (`precision: ...`) goes before a finding of code that something is missing."""
from __future__ import annotations

import json
import re
import shutil
from functools import lru_cache
from pathlib import Path

from . import doubts, fields, proof, settings, shellwrite, trace
from .redact import likely
from .state import Mission, read_json, write_json

SPEC = Path(__file__).resolve().parents[2] / "spec" / "practices.json"
FOUND = "slow-paths.json"
MOST_TEXT = 200_000


@lru_cache(maxsize=1)
def spec() -> dict:
    return json.loads(SPEC.read_text(encoding="utf-8"))


NAMES = tuple(x["id"] for x in spec()["practices"])
ASK = {x["id"]: x["ask"] for x in spec()["practices"]}
BESIDE = ("limit", "confirmed")  # asked for only together with something else that is missing: alone they are not worth another turn

GPU = re.compile(r"\b(?:gpus?|cuda|nvidia\w*|vram|vllm|sglang|nccl|rocm\w*)\b", re.I)
GPU_CODE = re.compile(r"\bcuda\b|\bcupy\b|\bhip\b|\bjax\b")
WAITS_FOR_GPU = re.compile(r"synchronize\(|cuda\.Event|block_until_ready|elapsed_time\(|\.item\(\)|\.cpu\(\)|\.tolist\(\)|\.numpy\(\)|get_default_memory_pool|wait_stream|cudaDeviceSynchronize|cudaStreamSynchronize|cudaEvent")
LIMITS = {
    "computing": r"compute[- ]bound|cpu[- ]bound|comput\w+|arithmetic|flops|instructions?|matmul\w*",
    "memory": r"memory[- ]bound|(?:memory|dram|hbm) (?:bandwidth|latency|access\w*)|cache miss\w*|allocat\w*|cop(?:y|ies|ying)",
    "data or storage": r"i/?o|disks?|storage|data ?load\w*|(?:waits?|waiting) (?:for|on) (?:the )?(?:data|input|batch\w*)|reads? (?:the )?files?|read(?:ing)? from disk",
    "network": r"network|communicat\w*|all[- _]?reduce|collectives?|bandwidth between|round trips?",
    "waiting": r"wait\w*|queu\w*|locks?|lock contention|idle|starv\w*|stall\w*|synchroni\w*|serial\w*|one (?:by|at a|after)",
    "overhead": r"overhead|dispatch|launch\w*|interpreter|(?:in|by|pure) python|python loops?|per[- ]call|recompil\w*|start-?up",
}
LOWER = re.compile(r"(?<![a-z\d])(?:fp?16|bf16|bfloat16|float16|fp8|fp4|f8|int8|int4|nf4|awq|gptq|quanti[sz]\w*|autocast|(?:cuda|torch) amp|(?:allow )?tf32|load in [48]bit|(?:set )?float32 matmul precision)(?![a-z\d])", re.I)
HALF = re.compile(r"\.half\(\)")
QUALITY = re.compile(r"(?:^|_)(?:loss|acc|accuracy|perplexity|ppl|bleu|rouge\w*|f1|exact_match|wer|psnr|ssim|fid|auc|mse|mae|kl\w*|top1\w*|score)(?:_|$)", re.I)
SERVES = re.compile(r"\b(?:serv(?:es?|ing|ices?|ers?)|endpoints?|vllm|sglang|tgi|text-generation-inference|triton inference|ttft|tpot|(?:time to )?(?:the )?first token|requests?(?: per |/)s\w*|req/s|qps|rps|p9\d)\b", re.I)
LOAD = re.compile(r"(?:^|[\s/])(?:wrk2?|hey|ab|oha|k6|locust|genai-perf|vllm\s+(?:serve|bench)|sglang\S*|guidellm)(?=\s|$)")
TAIL = re.compile(r"p9\d|p_?9\d|percentile")
FIRST_TOKEN, LATER_TOKENS = re.compile(r"ttft|first_token"), re.compile(r"tpot|itl|inter_token|per_(?:output_)?token|time_between")
LLM = re.compile(r"\b(?:ttft|tpot|itl|tokens?|llms?|vllm|sglang|chat)\b", re.I)
KERNEL_FILE, KERNEL_CODE = {".cu", ".cuh", ".hip"}, re.compile(r"@triton\.jit|\bCUDAExtension\b|\bRawKernel\(|\bElementwiseKernel\(|\b__global__\b|\bload_inline\(")
BUILT_IN = re.compile(r"torch\.compile|torch_?inductor|scaled_dot_product|cu_?blas|cutlass|cudnn|built[- ]?in|library(?:'s)? (?:version|kernel|function)|compiled version", re.I)
MANY = re.compile(r"\b(?:[2-9]|\d{2,})\s?(?:x\s?)?(?:[\w-]+\s){0,2}gpus\b|\b(?:several|multiple|many|all) gpus\b|\bmulti-?(?:gpu|node)\b|--?(?:nproc[-_]per[-_]node|tensor-parallel-size|tp|num[-_]gpus|gpus-per-node)[ =](?:[2-9]|\d{2,})\b|\bworld[ _]size\W{1,3}(?:[2-9]|\d{2,})\b", re.I)
TALKS = re.compile(proof.LAYERS["network"].join((r"(?<![a-z])(?:", r")(?![a-z])")), re.I)
RANKS = re.compile(r"\brank\W{0,3}\d|\br\d+\s+\d|least_working_gpu|\bslowest (?:rank|gpu|node)|\bstraggler|\bper[- ]?(?:rank|gpu)\b|\bgpu\W{0,3}\d+\b", re.I)


def gpu_here() -> bool:
    return bool(shutil.which("nvidia-smi") or shutil.which("rocm-smi"))


def _gpu(d: Path, cmds: list[str]) -> bool:
    """Is a GPU part of this job: this machine has one, or the words are about one that commands reach."""
    return gpu_here() or not trace._program(d) and bool(GPU.search(" ".join([_goal(d), *cmds])))


def accelerated(d: Path) -> bool:
    """Does this job concern a GPU or an AI library: by the goal, the commands, the project's code, or a profile of the GPU on record. An ordinary program is told nothing about GPUs (D-042)."""
    rows = trace.rows(d)
    if any(k.startswith("gpu_") and k.endswith("_share_pct") for r in rows for k in r.get("values") or {}) or (d / "gpu-profile.json").exists():
        return True
    code = "\n".join(_code(d, trace.versions(d)).values()) if (d / "v000.json").exists() else ""
    return bool(settings.AI.search(" ".join([_goal(d), *(r["cmd"] for r in rows), code])))


def _goal(d: Path) -> str:
    return str((read_json(d / "begun.json") or {}).get("goal") or "")


# ---- slow paths, while the job runs

def notice(d: Path, row: dict, text: str) -> str | None:
    """Look for messages about a slower path in what a command printed, and for a profiler that may not read the counters. Notes them in the row, and returns the remark for those that are new."""
    barred = refused(d, text)
    slow = _slow(d, row, text)
    return "\n".join(x for x in (barred, slow) if x) or None


def _slow(d: Path, row: dict, text: str) -> str | None:
    hits, gpu, text = [], None, text[:MOST_TEXT]
    for x in spec()["slow_paths"]:
        lines = [text[text.rfind("\n", 0, k.start()) + 1:].split("\n", 1)[0] for k in re.finditer(x["find"], text, re.I)]
        if len(lines) < x.get("times", 1) or x["id"] == "other" and hits:
            continue
        if x.get("gpu"):
            gpu = _gpu(d, [row["cmd"], *(r["cmd"] for r in trace.rows(d))]) if gpu is None else gpu
            if not gpu:
                continue
        hits.append((x, likely(" ".join(lines[0].split()))[:200]))
    if not hits:
        return None
    row["slow_paths"] = [x["id"] for x, _ in hits]
    old = read_json(d / FOUND) or {}
    new = [(x, line) for x, line in hits if x["id"] not in old]
    if not new:
        return None
    write_json(d / FOUND, {**old, **{x["id"]: {"line": line, "means": x["means"], "at": row["at"]} for x, line in new}})
    return "\n".join(f"aiperf: this output says \"{line}\". That can mean that {x['means']}. Check it before you tune anything else: a number that was measured on a slow path says little about the right one." for x, line in new)


# ---- a profiler that may not read the GPU's counters

COUNTERS = "counters-refused.json"
BARRED = re.compile(r"ERR_NVGPUCTRPERM|does not have permission to access NVIDIA GPU Performance Counters|RmProfilingAdminOnly", re.I)


def refused(d: Path, text: str) -> str | None:
    """Nsight Compute started but may not read the counters. Quote it once, name the setting that only an administrator changes, and let the work go on at once without them."""
    hit = BARRED.search(text[:MOST_TEXT])
    if not hit or (d / COUNTERS).exists():
        return None
    line = likely(" ".join(text[text.rfind("\n", 0, hit.start()) + 1:].split("\n", 1)[0].split()))[:200]
    write_json(d / COUNTERS, {"line": line})
    return (f"aiperf: the profiler says \"{line}\": it may not read the GPU's counters as this user. Only an administrator can allow it, by loading the driver with "
            "`NVreg_RestrictProfilingToAdminUsers=0` (a line `options nvidia NVreg_RestrictProfilingToAdminUsers=0` in /etc/modprobe.d, then a reload of the driver), which changes the machine and needs the user's yes. "
            "Go on now without the counters: the timeline (`perfctl profile --device gpu -- <command>`) and the times of the kernels need no such right. The record says that the counters were not read.")


# ---- what the program's own files say

def _code(d: Path, n: int, only=None) -> dict:
    """{file: text} of the code in a stored version."""
    out = {}
    for f, x in trace.version(d, n)["files"].items():
        if (only is None or f in only) and Path(f).suffix.lower() in shellwrite.CODE_SUFFIXES | KERNEL_FILE:
            try:
                p = d / "objects" / str(x.get("sha"))
                if p.stat().st_size <= MOST_TEXT:
                    out[f] = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
    return out


def _added(d: Path) -> dict:
    """{file: the lines that the last version has and the original has not}."""
    if not trace._program(d):
        return {}
    files = set(trace.changed_here(d))
    old = {x.strip() for t in _code(d, 0, files).values() for x in t.splitlines()}
    return {f: "\n".join(x for x in t.splitlines() if x.strip() not in old and not x.strip().startswith(("#", "//"))) for f, t in _code(d, trace.versions(d), files).items()}


def _split(line: dict | None) -> dict | None:
    """A line of Claude's in the form of the steps: what code found out about its figures is evidence."""
    if not line:
        return None
    more = {k: v for k, v in line.items() if k not in ("state", "by", "reason")}
    return {**{k: line[k] for k in ("state", "by", "reason")}, **({"evidence": more} if more else {})}


def _words(text: str) -> str:
    return re.sub(r"[_.\-]+", " ", text)


# ---- the state of each practice

def evaluate(m: Mission, d: Path, rows: list[dict], told) -> list[dict]:
    """The state of every practice, in the form of the steps. `told(name)`: Claude's own line on it, if there is one."""
    from . import steps
    slo, whys = m.raw().get("slo") or {}, [w["text"] for w in proof._whys(d) if w.get("text")]
    metric = slo.get("outcome_metric") or ""
    verdicts = [read_json(p) or {} for p in sorted((m.root / "verdicts").glob("[0-9]*.json"))]
    gone = {x for part in steps._still_there(verdicts, d)[1:] for x in part}
    todo = [(n, x) for n, x in enumerate(proof.changes(d, rows), 1) if not proof.UNDOES.search(x["what"])]
    here = [(n, x) for n, x in todo if str(n) not in gone]
    # A program whose versions were all turned down is back at its original.
    if trace._program(d) and verdicts and not any(v.get("verdict") in ("accept", "void") for v in verdicts):
        here = []
    names = [*dict.fromkeys(k for r in rows for k in [*(r.get("values") or {}), *(r.get("pairs") or {}), *(p["name"] for p in r.get("parts") or [])])]
    cmds = [r["cmd"] for r in rows]
    about = " ".join([_goal(d), *cmds])
    out = {}

    def put(name: str, state: str, reason: str | None = None, **evidence) -> None:
        got = _split(told(name)) if state == "missing" else None
        evidence = {**(got or {}).pop("evidence", {}), **evidence, **({"code_found": reason} if got and reason else {})}
        out[name] = {"practice": name, **(got or {"state": state, "by": "code", **({"reason": reason} if reason else {})}), **({"evidence": evidence} if evidence else {})}

    # what limits the largest part
    text = "\n".join(whys)
    kinds = [k for k, find in LIMITS.items() if re.search(rf"(?<![a-z])(?:{find})(?![a-z])", text, re.I)]
    if not todo:
        put("limit", "not_applicable", "nothing was changed")
    elif own := _split(told("limit")):
        out["limit"] = {"practice": "limit", **own}
    elif kinds:
        out["limit"] = {"practice": "limit", "state": "stated", "by": "claude", "reason": f"the reasons for the changes speak of {', '.join(kinds)}"}
    else:
        put("limit", "missing", "no reason for a change says what limits the part that it goes after")

    # measured again after the change
    again, lost, same = [], [], []
    for n, x in here:
        hit = next((p for p in x["parts"] if x["text"] and proof._named(p["name"], x["text"])), None)
        if hit is None:
            continue
        later = [r for r in rows[x["row"]:] if r.get("parts")]
        after = next((p for r in later for p in r["parts"] if p["name"] == hit["name"]), None)
        if after is None and any(r["key"] in x["by"] for r in later):
            again.append(f"change {n}: {hit['name']} {proof._size(hit)} before, no longer among the parts after")
        elif after is None:
            lost.append(f"{hit['name']} (change {n})")
        else:
            by = "s" if "s" in hit and "s" in after else "share"
            again.append(f"change {n}: {hit['name']} {proof._size(hit)} before, {proof._size(after)} after")
            if by in hit and by in after and after[by] > 0.97 * hit[by]:
                same.append(f"{hit['name']} (change {n})")
    if lost:
        put("confirmed", "missing", f"not measured again after the change that went after it: {', '.join(lost)}", **({"measured": again} if again else {}))
    elif again:
        put("confirmed", "done", f"did not get smaller: {', '.join(same)}. A gain, if there is one, comes from somewhere else" if same else None, how="; ".join(again))
    else:
        put("confirmed", "not_applicable", "no change that is still in place names a measured part")

    # slow paths
    found, last = read_json(d / FOUND) or {}, {}
    for r in rows:
        if not r.get("change") and not r.get("read"):
            last[r["key"]] = r
    seen = {i for r in rows for i in r.get("slow_paths") or []}
    still = {i for r in last.values() for i in r.get("slow_paths") or []}
    if still:
        put("fallback", "missing", "; ".join(f"\"{found[i]['line']}\": {found[i]['means']}" for i in found if i in still) + ". The last run still said so, and nobody dealt with it")
    elif rows:
        put("fallback", "done", how=f"{', '.join(sorted(seen))}: gone in the last run of the same command" if seen else f"no message that AIPERF knows about a slower path in what {len(rows)} commands printed")
    else:
        put("fallback", "not_measured", "no command was run")

    # lower precision
    added = _added(d) if here else {}  # a change that was tried and turned down counts for `checks` only through its command
    lower = [f"change {n}" for n, x in here if x["kind"] == "system" and LOWER.search(_words(x["what"]))] + [f for f, t in added.items() if LOWER.search(_words(t)) or HALF.search(t)]
    if not lower:
        put("precision", "not_applicable", "AIPERF recognised no change that lowers the precision")
    else:
        checked = _quality(rows) or (says if trace._program(d) and (says := proof.sure(m, d)[1]).startswith("yes") else None)
        put("precision", "done", how=f"{', '.join(lower[:4])} lowers it. {checked}") if checked else put("precision", "missing", f"{', '.join(lower[:4])} lowers the precision, and no command printed the accuracy or the loss before and after")

    # the clock and the GPU
    mine = {f for f in trace.version(d, trace.versions(d))["files"] if Path(f).name in about or f in added} if gpu_here() and metric != trace.WALL else set()
    clocks = {f: t for f, t in _code(d, trace.versions(d), mine).items() if doubts.CLOCK.search(t) and GPU_CODE.search(t)}
    blind = [f for f, t in clocks.items() if not WAITS_FOR_GPU.search(t)]
    if blind:
        put("timing", "missing", f"{', '.join(blind[:4])} reads the clock around GPU work, and AIPERF found no line in it that waits for the GPU")
    elif clocks:
        put("timing", "done", how=f"{', '.join(list(clocks)[:4])} has lines that wait for the GPU. Found by words: whether they stand in the right place, and whether the first runs are left out as warm-up, is not known")
    else:
        put("timing", "not_applicable", "the time is that of the whole command" if metric == trace.WALL else "AIPERF found no program here that times GPU work itself")

    # slow requests
    if not (SERVES.search(about) or any(LOAD.search(c) for c in cmds)):
        put("tail", "not_applicable", "AIPERF recognised no service that answers requests")
    else:
        flat = [k.lower().replace(" ", "_") for k in names]
        has = lambda find: any(find.search(k) for k in flat)  # noqa: E731
        lacks = [] if has(TAIL) or not any(r.get("values") for r in rows) else ["p95 or p99"]
        if LLM.search(about + " " + _words(" ".join(flat))):
            lacks += [w for w, find in (("the time to the first token", FIRST_TOKEN), ("the time per later token", LATER_TOKENS)) if not has(find)]
        put("tail", "missing", f"no command printed {', '.join(lacks)}") if lacks else put("tail", "done", how="printed: " + ", ".join(k for k in names if TAIL.search(k.lower()) or FIRST_TOKEN.search(k.lower()) or LATER_TOKENS.search(k.lower()))[:300])

    # an own kernel
    kernels = [f for f, t in added.items() if t.strip() and (KERNEL_CODE.search(t) or Path(f).suffix.lower() in KERNEL_FILE and f not in trace.version(d, 0)["files"])]
    if not kernels:
        put("kernel", "not_applicable", "AIPERF recognised no change that adds a GPU kernel")
    elif tried := next((c for c in [*cmds, *_code(d, 0).values()] if BUILT_IN.search(c)), None) or next((t for t in whys if BUILT_IN.search(t)), None):
        put("kernel", "stated" if tried in whys else "done", how=f"{', '.join(kernels[:4])} adds one. The built-in or compiled version was named before: {BUILT_IN.search(tried).group()}")
    else:
        put("kernel", "missing", f"{', '.join(kernels[:4])} adds a GPU kernel, and AIPERF saw no trial of the library's or the compiler's own version")

    # several GPUs
    if not MANY.search(about):
        put("scaling", "not_applicable", "AIPERF recognised no job on several GPUs")
    else:
        talk = [k for k in names if TALKS.search(k.replace("-", "_"))]
        ranks = any(RANKS.search(f"{r.get('said') or ''} {' '.join(r.get('values') or {})}") for r in rows if not r.get("change"))
        lacks = [w for w, ok in (("the time spent on communication", talk), ("the GPUs or ranks one by one", ranks)) if not ok]
        put("scaling", "missing", f"no command printed {' or '.join(lacks)}") if lacks else put("scaling", "done", how=f"printed: {', '.join(talk[:4])}, and numbers for single GPUs or ranks")

    # the settings that were shown for the largest part
    own = told("checks")
    did, shown = settings.states(d, rows, "\n".join([*added.values(), *(x["what"] for _, x in todo if x["kind"] == "system"), *(r["cmd"] for r in rows[(read_json(d / settings.SHOWN) or {}).get("row", 0):])]), (own or {}).get("reason"))
    if not did:
        put("checks", "not_applicable", "no setting that AIPERF knows belongs to the largest part, or the time was not split")
    else:
        open_ = [x["id"] for x in did if x["state"] == "missing"]
        how = "; ".join(f"{x['id']}: {x['state']}" for x in did if x["state"] != "missing")
        out["checks"] = {"practice": "checks", "state": "missing" if open_ else "done" if all(x["why"] == "a change names it" for x in did) else "stated", "by": "code" if open_ or not own else "claude",
                         **({"reason": f"nobody said what came of {', '.join(open_)}"} if open_ else {}), "evidence": {"part": shown["part"], "settings": did, **({"how": how} if how else {})}}
    return [out[k] for k in NAMES]


def _quality(rows: list[dict]) -> str | None:
    """A measure of the answers that was printed both before the first change and after the last one."""
    at = [i for i, r in enumerate(rows) if r.get("change") or r["version"]]
    if not at:
        return None
    last = max([i for i, r in enumerate(rows) if r.get("change")] + [i for i in range(1, len(rows)) if rows[i]["version"] != rows[i - 1]["version"]] + [at[0]])

    def take(part: list) -> dict:
        got: dict = {}
        for r in part:
            if not r.get("change"):
                got.update({k.lower(): str(v)[:16] for k, v in (r.get("results") or {}).items()})
                got.update({k.lower(): f"{v['value']:.6g}" for k, v in (r.get("values") or {}).items() if QUALITY.search(k) and fields.kind(k, v.get("unit")) != "time"})
        return got
    a, b = take(rows[:at[0]]), take(rows[last:])
    return "; ".join(f"{k} {a[k]} before and {b[k]} after" for k in a if k in b) or None


def lacking(m: Mission, session: str | None = None, beside: bool = False) -> list[str]:
    """What to ask for when the turn ends. `beside`: something else is asked for as well, so the lesser ones can come with it."""
    from . import steps
    doc = steps.evaluate(m, session)
    changed = any(x["step"] == "change" and x["state"] == "done" for x in doc["steps"])
    return [x["practice"] for x in doc.get("practices") or [] if x["state"] == "missing" and changed and (beside or x["practice"] not in BESIDE)]


def table(doc: dict) -> list[str]:
    """For the report: those that apply, then the names of the others."""
    got, by = doc.get("practices") or [], {x["id"]: x for x in spec()["practices"]}
    if not got:
        return []
    L = ["## The book's working practices", "", "Which of them apply is found by words, so take it as a hint.", "", "| Practice | State | What shows it, or why not | Chapters |", "| --- | --- | --- | --- |"]
    for x in got:
        if x["state"] != "not_applicable" or x["by"] == "claude":
            ev = x.get("evidence") or {}
            loose = (ev.get("figures") or {}).get("not_measured")
            shown = ". ".join(str(v) for v in (x.get("reason"), ev.get("how") or "; ".join(ev.get("measured") or [])) if v)
            L.append(f"| {by[x['practice']]['title']} | {'**missing**' if x['state'] == 'missing' else x['state'].replace('_', ' ')} | {proof._cell(shown, 400)}" + (f" **Not backed by a measurement: {', '.join(loose[:6])}**" if loose else "") + f" | {by[x['practice']]['chapters']} |")
    gpu = lambda name: re.search(r"\bgpus?\b|\bkernel\b", by[name]["title"], re.I)  # noqa: E731
    plain = doc.get("plain")  # an ordinary program: the practices about GPUs are not even named
    rest = [by[x["practice"]]["title"].lower() for x in got if x["state"] == "not_applicable" and x["by"] != "claude" and not (plain and gpu(x["practice"]))]
    return L + ["", f"Does not apply here: {'; '.join(rest)}." if rest else "", ""]
