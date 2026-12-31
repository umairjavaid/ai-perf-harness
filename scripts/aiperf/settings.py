"""The machine and the well-known settings, brought into a `/perf` job where they fit the largest measured part (D-041).

Code reads the machine once (only reading, `hwprobe`) and keeps what it found in the record. When the time is split, the findings and the items of spec/checklist.json that belong to the
field of the largest part are shown, MOST at a time, those that something printed points to first, without those already in place. None is a change: each is something to check, and what alters the host or the accuracy needs the user's yes.
Which takeaway of the book leads to which item is in spec/takeaways.json. For an ordinary program that names no GPU and no AI library nothing is shown."""
from __future__ import annotations

import re
from pathlib import Path

from . import checklist, hwprobe, nudge, proof, roster, trace
from .redact import likely
from .state import Mission, now_iso, read_json, write_json

MOST, TIMES = 4, 3
MACHINE, SHOWN = "machine.json", "settings.json"
FIELDS = {  # of the largest part, by the words of its name
    "data": r"data\w*|dataset|load(?:er|ing)?|read\w*|disk|io|storage|input|preproc\w*|fetch\w*|(?:decode|resize)_(?:image|jpeg)\w*|(?:image|jpeg)_decode|collate|augment\w*",
    "copy": r"cop(?:y|ies)|h2d|d2h|memcpy\w*|transfers?|to_device|to_gpu|upload|download|pin\w*",
    "cpu": r"cpu|token[iz]\w*|preproc\w*|collate|augment\w*|host|python|numa|threads?",
    "network": r"network|comm\w*|nccl\w*|all_?reduce|all_?gather|all_?to_?all|reduce_scatter|broadcast|collectives?|grad\w*_sync|sync_grad\w*|exchange|rdma|kv_transfer",
    "compute": r"forward|fwd|backward|bwd|matmul|gemm|attention|attn|mlp|optimi[sz]er|opt_step|model|kernels?|compute|conv\w*|gpu_(?:work|busy|time)|denois\w*|unet",
    "kernel": r"kernels?|stencil|\w*_kernel|\w*_cu",
    "launch": r"launch\w*|dispatch\w*|enqueue|overhead|python|framework|small_ops|eager",
    "compile": r"(?:re)?compil\w*|jit|xla_compile|warm_?up|dynamo|inductor",
    "memory": r"vram|kv_cache|cache_full|oom|offload\w*|evict\w*|preempt\w*|alloc\w*|malloc|free|activations?|optimi[sz]er_states?|peak_mem\w*|(?:gpu_)?memory",
    "prefill": r"prefill|ttft|prompt\w*|first_token",
    "decode": r"decode|decoding|tpot|itl|generat\w*|per_token|inter_token|sampling",
    "queue": r"queue\w*|schedul\w*|batching|admission|backlog|waiting_requests",
    "start": r"start\w*|init\w*|launch_server|cold\w*|load_(?:model|weights)|weights|image_pull|pull",
    "wait": r"idle|stall\w*|sync\w*|wait\w*|barrier\w*|blocked|gap",
    "checkpoint": r"checkpoint\w*|ckpt|sav(?:e|ing)|log(?:s|ging)?",
    "power": r"throttl\w*|clock\w*|thermal",
    "shared": r"other_process\w*|neighbou?r\w*|contention",
}
KERNEL = re.compile(r"@triton\.jit|\bCUDAExtension\b|\bRawKernel\(|\bElementwiseKernel\(|\b__global__\b|\bload_inline\(")  # the program brings a kernel of its own, so its computing is one
AI = re.compile(r"\b(?:torch|jax|tensorflow|cupy|vllm|sglang|triton|cuda|gpus?|nvidia\S*|training|inference|llms?|ttft|tpot)\b|__global__", re.I)
FINDINGS = {  # those of hwprobe that belong to a field; the ones for "any" make every measurement doubtful
    "ON_BATTERY": "any", "POWER_SAVER": "any", "MEMORY_PRESSURE": "any", "GPU_PRESENT_UNUSABLE": "any", "PCIE_LINK_DEGRADED": "copy data", "MEMLOCK_LOW": "copy network", "MULTI_NUMA": "cpu copy data",
    "CPU_GOVERNOR": "cpu data start", "THP_ALWAYS": "cpu", "GPU_PERSISTENCE_OFF": "start", "MIG_ENABLED": "compute memory", "GPU_MEMORY_IN_USE": "memory compute", "CGROUP_LIMITS": "cpu data",
    "GPU_HOT": "any", "ECC_OFF": "compute memory", "NVLINK_INACTIVE": "network copy", "MTU_SMALL": "network", "SWAP_IN_USE": "cpu memory data",
    "SMALL_SHM": "data network cpu", "DEBUG_ENV_SET": "any", "NCCL_ENV_OVERRIDE": "network copy",
}
SIGNS = {  # messages of the tools that point to one field, when the name of the largest part points to none
    "memory": r"\bCUDA out of memory\b|\bOutOfMemoryError\b|\bout of memory\b|\bOOM\b|\bRESOURCE_EXHAUSTED\b",
    "compile": r"\bRecompiling function\b|\bGraph break\b|recompile_limit",
    "network": r"\bNCCL (?:WARN|INFO) .*(?:NET/Socket|timeout|Timeout)|\bProcessGroupGloo\b",
}
STRAGGLER = re.compile(r"\bstraggl\w*|\bslow(?:est)? (?:rank|gpu|node|worker)s?\b|\b(?:one|a single|a) (?:rank|worker)\b[^.\n]{0,30}\bslow\w*|\b(?:rank|gpu|node) \d+ (?:is|was) (?:slow\w*|behind)", re.I)
ENGINES = ("vllm", "sglang", "tensorrt-llm", "triton inference", "llama.cpp", "ollama", "torchserve")
INSTEAD = {"numa-pinning": "MULTI_NUMA", "gpu-persistence": "GPU_PERSISTENCE_OFF", "thp-setting": "THP_ALWAYS"}  # items that the reading of the machine answers: shown by the finding, or not at all
HOST = {"CPU_GOVERNOR", "THP_ALWAYS", "GPU_PERSISTENCE_OFF", "POWER_SAVER"}
ANSWER = (("tried", r"\btried\b|\bset (?:it|to|now)\b|\bchanged\b|\bkept\b|\bmeasured\b|\bfaster\b|\bslower\b"), ("already set", r"\balready\b|\bis (?:on|set|enabled)\b"),
          ("does not apply", r"\bnot (?:apply|applicable|relevant|needed)\b|\bn/?a\b|\bno (?:need|gpu|container|network)\b|\bdoes(?:n't| not)\b"), ("left", r"\bleft\b|\blater\b|\bneeds? (?:the user|a yes|your)\b|\bbecause\b|\bsince\b|\bnot\b|\btoo\b"))


def machine(d: Path) -> dict:
    """What this machine is and which settings stand out, read once for a job. `not_known` when it cannot be read."""
    got = read_json(d / MACHINE)
    if got is None:
        write_json(d / MACHINE, {"not_known": "the reading did not finish"})  # a hook that is stopped here does not try again
        try:
            inv = hwprobe.probe()
            got = {"at": now_iso(), **{k: inv.get(k) for k in ("cpu", "numa", "memory", "accelerator", "nvidia", "network", "storage", "tools", "power", "env", "findings")}}
        except Exception as e:  # noqa: BLE001  the record is worth more than its environment
            got = {"not_known": str(e)[:200]}
        write_json(d / MACHINE, got)
    return got


def field(part: str) -> set[str]:
    """The fields that the name of a part belongs to. `queue wait` is a queue and `data wait` is data: `wait` alone says the least, so it only counts when nothing else fits."""
    name = re.sub(r"\s*\(.*$", "", re.sub(r"(?<=[a-z\d])(?=[A-Z])", "_", part)).lower()
    name = re.sub(r"[^a-z\d]+", "_", name).strip("_")
    got = {k for k, words in FIELDS.items() if re.search(rf"(?:^|_)(?:{words})(?:_|$)", name)}
    if re.search(r"(?:^|_)(?:load_(?:model|weights)|weights)(?:_|$)", name):
        got.discard("data")
    if re.search(r"(?:^|_)(?:kv_transfer|kv_cache_transfer|cache_transfer)(?:_|$)", name):
        got = {"network", "copy"}
    if re.search(r"(?:^|_)(?:grad\w*|all)_(?:sync|reduce)", name):
        got = {"network"}
    return got - {"wait"} or got


def of_a_gpu_profile(text: str) -> tuple[str, set[str]] | None:
    """(the largest part, its fields) in what `perfctl goodput` and `perfctl profile --device gpu` print: the kernels, the copies, or what the host does while the GPU waits."""
    share = {k: float(m.group(1)) for k in ("working", "copy", "idle") if (m := re.search(rf"^gpu_{k}_share_pct=([\d.]+)", text, re.M))}
    if len(share) < 3:
        return None
    most = max(share, key=share.get)
    if most == "copy":
        return "the copies to and from the GPU", {"copy"}
    if most == "idle":
        host = re.search(r"On the host while the GPU waits[^\n]*\n\s+[\d.]+%\s+([^\n]+)", text)
        fits = field(host.group(1)) - {"compute", "kernel"} if host else set()
        return f"the time in which the GPU waits{f' ({host.group(1).strip()[:60]})' if host else ''}", fits or {"wait", "data"}
    top = re.search(r"Largest kernels, time on the GPU:\n([^\n:]+):", text)
    return f"the kernels on the GPU{f' (first {top.group(1)[:60]})' if top else ''}", {"compute"} | (field(top.group(1)) & {"network"} if top else set())


def _source(d: Path) -> str:
    """The code of the project, for what it already sets."""
    from . import practices
    old = trace.version(d, trace.versions(d))["files"]
    return "\n".join(practices._code(d, trace.versions(d), set(sorted(old)[:300])).values())


def _facts(m: Mission, hw: dict, about: str, here: bool) -> dict:
    f = roster.facts(m, hw if here else {})
    if not here:  # what the system has is known from the words only, and what they do not say excludes nothing
        many = re.search(r"\b(\d+)\s?(?:x\s?)?(?:[\w-]+\s){0,2}(gpu|node)s?\b", about, re.I)
        one = bool(many and many.group(1) == "1" or re.search(r"\b(?:one|a single|single) (?:[\w-]+ )?gpu\b", about, re.I))
        tpu = bool(re.search(r"\btpus?\b", about, re.I))
        f.update(has=["tpu"] if tpu else ["nvidia_gpu", "container"], inventory=True, gpus=1 if one else 99, nodes=1 if one or re.search(r"\b(?:one|1|single) (?:node|machine|server)\b", about, re.I) else 99)
    words = "training" if re.search(r"\btrain\w*|\boptimizer\.step\b|\.backward\(", about, re.I) else "inference" if re.search(r"\b(?:serv(?:e|es|ing)|inference|vllm|sglang|ttft|tpot|requests?|generate|p9\d)\b", about, re.I) else None
    f["task"] = f["task"] or words
    return f


def pick(fits: set[str], facts: dict, codes: set[str], here: bool, code: str, cmds: str, said: str, read: bool, now: str = "") -> tuple[list[dict], list[str]]:
    """(the items of the checklist that fit, best first, and the ids of those already in place). What a sign points to goes first, then what this field is the main one of.
    What is already in place is read from the code and the commands (`cmds`), or from an output that calls it on. `said`: the goal, the commands and what they printed; `now`: what the last command printed."""
    found, already = [], []
    for n, x in enumerate(checklist.items()):
        of, all_ = x.get("fits") or [], f"{code}\n{said}"
        if not of or not ("any" in of or fits & set(of)):
            continue
        need = {k: v for k, v in x["applies_when"].items() if k != "engine"}
        engine = x["applies_when"].get("engine")
        sign = x.get("sign") and re.search(x["sign"], all_, re.I)
        named = {e for e in ENGINES if e in all_.lower()}
        if (roster.why_not({"applies_when": need}, facts) or need.get("task") and facts["task"] and facts["task"] not in need["task"]
                or engine and named and not named & set(engine) or x.get("sign") and not sign or here and x["id"] in INSTEAD and read
                or here and x.get("only") and not re.search(x["only"], code) or x.get("container") and not re.search(r"\b(?:docker|podman|kubectl|container\w*|pods?)\b", all_, re.I)):
            continue
        if x.get("seen") and (re.search(x["seen"], f"{code}\n{cmds}", re.I) or re.search(rf"(?:{x['seen']})[\"']?\s*[=:]?\s*[\"']?(?:on|true|yes|enabled)\b", said, re.I)):
            already.append(x["id"])
        else:
            find = x.get("sign") or x.get("hint")
            words = len({k.group().lower() for k in re.finditer(find, said, re.I)}) if find else 0
            fresh = bool(now and find and re.search(find, now, re.I))
            found.append((-3 * fresh - 2 * min(words, 2) - 2 * (of[0] in fits) + (0 if not x.get("only") else -1 if here else 1), n, x))
    return [x for _, _, x in sorted(found, key=lambda k: k[:2])], already


def show(m: Mission, d: Path, row: dict, part: str | None, text: str = "") -> str | None:
    """When the time is split for the first time: note the machine, and say what is worth a check for this part. Later again when another field becomes the largest, or a tool prints a sign of something new. TIMES at most."""
    doc, of_gpu = read_json(d / SHOWN) or {}, of_a_gpu_profile(text)
    part = of_gpu[0] if of_gpu else part
    if doc.get("off") or len(doc.get("moments") or []) >= TIMES or not part and not (doc and row.get("values")):
        return None
    here, rows = not nudge._no_program(m), trace.rows(d)
    code = _source(d) if here else ""
    goal = (read_json(d / "begun.json") or {}).get("goal") or ""
    said = "\n".join([goal, *(r["cmd"] for r in rows), *(str(r.get("said") or "") for r in rows[-20:]), text[:20000]])
    if not AI.search(f"{goal} {' '.join(r['cmd'] for r in rows)} {code}"):
        write_json(d / SHOWN, {"at": now_iso(), "off": "no GPU and no AI library is named", "shown": [], "already": []})
        return None
    fits = of_gpu[1] if of_gpu else field(part) if part else set()
    if part and not doc and STRAGGLER.search(said):
        fits = fits | {"wait"}  # one rank, GPU or node behind the others: the waiting of the rest is the field too
    if not fits and (sign := next((k for k, find in SIGNS.items() if re.search(find, said if part and not doc else text[:20000], re.I)), None)):
        fits = {sign}  # a name that says nothing about its field, beside a message that does; later only what this command printed
    if doc and not fits:  # a tool's own numbers, not a part of the time
        part = None
    if KERNEL.search(code) and fits & {"compute"}:
        fits.add("kernel")
    before = {x["id"] for x in doc.get("shown") or []}
    later, fresh = bool(doc), fits - set(doc.get("seen_fields") or [])
    if later and part and part == doc.get("part") and not fresh:
        part = None  # the same part again: only a new sign counts
    hw = machine(d) if here else {}
    items, already = pick(fits | set(doc.get("seen_fields") or []), _facts(m, hw, f"{said} {code}", here), {x["code"] for x in hw.get("findings") or []}, here, code, "\n".join(r["cmd"] for r in rows), said, hw.get("findings") is not None, text if later else "")
    if later:
        new = fresh if part else set()
        items = [x for x in items if x.get("sign") and re.search(x["sign"], text[:20000], re.I) and x["fits"][0] in fits | set(doc.get("seen_fields") or []) or new & set(x["fits"])]
    out = []
    for x in hw.get("findings") or []:
        of = FINDINGS.get(x["code"], "").split()
        if "any" in of or fits & set(of):
            out.append({"id": x["code"].lower().replace("_", "-"), "text": x["message"], "asks": x["code"] in HOST and "host", "from": "this machine"})
    out += [{"id": x["id"], "text": f"{x['title']}. {x['how_to_check']}", "asks": x.get("asks") or False, "from": "the checklist", "chapters": x["book_ref"], **({"tool": x["tool"]} if x.get("tool") else {})} for x in items]
    out = [x for x in out if x["id"] not in before][:MOST]
    if later and not out:
        return None
    write_json(d / SHOWN, {"at": doc.get("at") or now_iso(), "here": here, "row": doc.get("row", len(rows)), "part": part or doc.get("part"), "fields": sorted(fits or doc.get("fields") or []), "seen_fields": sorted(set(doc.get("seen_fields") or []) | fits),
                           "shown": [*(doc.get("shown") or []), *out], "already": sorted({*(doc.get("already") or []), *already} - before - {x["id"] for x in out}),
                           "moments": [*(doc.get("moments") or []), *([{"at": now_iso(), "part": part or doc.get("part"), "ids": [x["id"] for x in out]}] if out else [])]})
    if not out:
        return None
    cut = lambda t: t if len(t) <= 230 else t[:230].rsplit(" ", 1)[0] + " ..."  # noqa: E731
    yes = {"host": " (changes the machine or the service: needs the user's yes)", "accuracy": " (can change the answers: needs the user's yes and a quality check)"}
    names = {x["tool"] for x in out if x.get("tool") in hwprobe.TOOLS}
    have = hw.get("tools") or {}
    lack = sorted(x for x in names if have and not have.get(x))
    return (f"aiperf: worth a check for {part or 'what this shows'}, from the book's practices and this machine: " + "; ".join(f"`{x['id']}`{yes.get(x['asks'], '')} {cut(x['text']).rstrip('.')}" for x in out)
            + "." + (f" Not installed here: {', '.join(lack)} (`python3 {nudge.PERFCTL} tools`)." if lack else "") + " Take only what a measurement supports. End with one line `checks:` that says for each name: tried, already set, does not apply, or left and why.")


def states(d: Path, rows: list[dict], changed: str, told: str | None) -> tuple[list[dict], dict]:
    """([{id, state, why}] of what was shown, the note itself). A change that names the setting is `tried`; otherwise Claude's own words, or nothing."""
    doc = read_json(d / SHOWN) or {}
    known, out = {x["id"]: x for x in checklist.items()}, []
    clauses = [c for c in re.split(r"[;\n]|(?<=[a-z\d)])\.\s|,\s(?=`?[a-z]+-[a-z-]+\b)", told or "") if c.strip()]
    for x in doc.get("shown") or []:
        seen = (known.get(x["id"]) or {}).get("seen")
        words = next((c.strip() for c in clauses if x["id"] in c.lower().replace("_", "-")), None)
        if seen and re.search(seen, changed, re.I):
            out.append({"id": x["id"], "state": "tried", "why": "a change names it"})
        elif words:
            rest = words.lower().replace(x["id"], "")
            out.append({"id": x["id"], "state": next((k for k, find in ANSWER if re.search(find, rest)), "answered"), "why": likely(words)[:200]})
        else:
            out.append({"id": x["id"], "state": "missing", "why": None})
    return out, doc


def section(d: Path) -> list[str]:
    """For the report: what stood out on this machine, and what the code already set."""
    hw, doc = read_json(d / MACHINE), read_json(d / SHOWN) or {}
    L = []
    if hw:
        found = hw.get("findings") or []
        L += ["## The machine", "", f"It could not be read: {proof._cell(hw['not_known'])}." if hw.get("not_known") else "Read once, nothing was changed." + ("" if found else " No setting stood out."), "",
              *[f"- {proof._cell(x['message'], 300)}" for x in found[:12]], ""]
    if doc.get("already"):
        L += [f"Settings for {proof._cell(doc['part'], 80)} that the code or a command already names: {', '.join(doc['already'])}.", ""]
    if barred := read_json(d / "counters-refused.json"):
        L += ["## The GPU's counters", "", f"Not read: the profiler said \"{proof._cell(barred['line'], 200)}\". Only an administrator can allow it (`NVreg_RestrictProfilingToAdminUsers=0`), so what needs them is not measured.", ""]
    return L
