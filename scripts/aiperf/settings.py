"""The machine and the well-known settings, brought into a `/perf` job where they fit the largest measured part (D-041).

Code reads the machine once (only reading, `hwprobe`) and keeps what it found in the record. When the time is split for the first time, the findings and the items of spec/checklist.json that belong to the
field of the largest part are shown, MOST at most, without those that the code already sets. None is a change: each is something to check, and what alters the host or the accuracy needs the user's yes.
For an ordinary program without a GPU nothing is shown."""
from __future__ import annotations

import re
from pathlib import Path

from . import checklist, hwprobe, nudge, proof, roster, trace
from .redact import likely
from .state import Mission, now_iso, read_json, write_json

MOST = 4
MACHINE, SHOWN = "machine.json", "settings.json"
FIELDS = {  # of the largest part, by the words of its name
    "data": r"data\w*|dataset|load\w*|read\w*|disk|io|storage|input|preproc\w*|fetch\w*|decode_(?:image|jpeg)\w*|collate",
    "copy": r"cop(?:y|ies)|h2d|d2h|memcpy|transfers?|to_device|to_gpu|pin\w*",
    "cpu": r"cpu|token[iz]\w*|preproc\w*|collate|host|python|numa|threads?",
    "network": r"network|comm\w*|nccl|all_?reduce|all_?gather|all_?to_?all|reduce_scatter|broadcast|collective\w*|grad\w*_sync|rdma",
    "compute": r"forward|fwd|backward|bwd|matmul|attention|optimi[sz]er|model|kernels?|compute|conv\w*|gemm",
    "memory": r"vram|kv\w*|oom|offload\w*|evict\w*|preempt\w*",
    "serving": r"queue\w*|prefill|decode|schedul\w*|ttft|batching",
    "start": r"start\w*|init\w*|launch\w*|driver|cold\w*|load_(?:model|weights)|weights",
    "wait": r"idle|stall\w*|sync\w*|wait\w*",
    "shared": r"other_process\w*|neighbou?r\w*|contention",
}
AI = re.compile(r"\b(?:torch|jax|tensorflow|cupy|vllm|sglang|cuda|gpus?|training|inference|llms?)\b", re.I)
FINDINGS = {  # those of hwprobe that belong to a field; the ones for "any" make every measurement doubtful
    "ON_BATTERY": "any", "POWER_SAVER": "any", "MEMORY_PRESSURE": "any", "GPU_PRESENT_UNUSABLE": "any", "PCIE_LINK_DEGRADED": "copy data", "MEMLOCK_LOW": "copy network", "MULTI_NUMA": "cpu copy data",
    "CPU_GOVERNOR": "cpu data start", "THP_ALWAYS": "cpu", "GPU_PERSISTENCE_OFF": "start", "MIG_ENABLED": "compute memory", "GPU_MEMORY_IN_USE": "memory compute", "CGROUP_LIMITS": "cpu data",
}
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
            got = {"at": now_iso(), **{k: inv.get(k) for k in ("cpu", "numa", "memory", "accelerator", "nvidia", "network", "storage", "tools", "power", "findings")}}
        except Exception as e:  # noqa: BLE001  the record is worth more than its environment
            got = {"not_known": str(e)[:200]}
        write_json(d / MACHINE, got)
    return got


def field(part: str) -> set[str]:
    name = re.sub(r"\s*\(.*$", "", part).lower()
    name = re.sub(r"[^a-z\d]+", "_", name).strip("_")
    return {k for k, words in FIELDS.items() if re.search(rf"(?:^|_)(?:{words})(?:_|$)", name)}


def _source(d: Path) -> str:
    """The code of the project, for what it already sets."""
    from . import practices
    old = trace.version(d, trace.versions(d))["files"]
    return "\n".join(practices._code(d, trace.versions(d), set(sorted(old)[:300])).values())


def _facts(m: Mission, hw: dict, about: str, here: bool) -> dict:
    f = roster.facts(m, hw if here else {})
    many = re.search(r"\b(\d+)\s?(?:x\s?)?(?:[\w-]+\s){0,2}(gpus|nodes)\b", about, re.I)
    if not here:
        f["has"] = ["nvidia_gpu"] * (not re.search(r"\btpus?\b", about, re.I)) + ["tpu"] * bool(re.search(r"\btpus?\b", about, re.I))
        f["inventory"] = True
        f["gpus"], f["nodes"] = 1 if many and many.group(1) == "1" else 99, 99  # not known: it may have several
    f["task"] = f["task"] or ("training" if re.search(r"\btrain\w*", about, re.I) else "inference" if re.search(r"\b(?:serv\w+|inference|vllm|sglang|ttft)\b", about, re.I) else None)
    return f


def show(m: Mission, d: Path, part: str) -> str | None:
    """At the first split: note the machine, and say what is worth a check for this part. Once in a job."""
    if (d / SHOWN).exists():
        return None
    here = not nudge._no_program(m)
    cmds = " ".join(r["cmd"] for r in trace.rows(d))
    code = _source(d) if here else ""
    about = f"{(read_json(d / 'begun.json') or {}).get('goal') or ''} {cmds}"
    hw = machine(d) if here else {}
    fits, doc = field(part), {"at": now_iso(), "part": part, "here": here, "row": len(trace.rows(d)), "shown": [], "already": []}
    if AI.search(f"{about} {code}"):
        for x in hw.get("findings") or []:
            of = FINDINGS.get(x["code"], "").split()
            if "any" in of or fits & set(of):
                doc["shown"].append({"id": x["code"].lower().replace("_", "-"), "text": x["message"], "asks": x["code"] in HOST, "from": "this machine"})
        facts = _facts(m, hw, about, here)
        items = [x for x in checklist.items() if fits & set(x.get("fits") or [])]
        for x in sorted(items, key=lambda x: x["fits"][0] not in fits):
            engine = x["applies_when"].get("engine")
            if (roster.why_not({"applies_when": {k: v for k, v in x["applies_when"].items() if k != "engine"}}, facts) or engine and not any(e in about.lower() for e in engine)
                    or here and x["id"] in INSTEAD and hw.get("findings") is not None or here and x.get("only") and not re.search(x["only"], code)
                    or x.get("container") and not re.search(r"\b(?:docker|podman|kubectl|container\w*|pods?)\b", about, re.I)):
                continue
            if x.get("seen") and re.search(x["seen"], f"{code}\n{cmds}", re.I):
                doc["already"].append(x["id"])
            else:
                doc["shown"].append({"id": x["id"], "text": f"{x['title']}. {x['how_to_check']}", "asks": bool(x.get("asks")), "from": "the checklist", "chapters": x["book_ref"]})
        doc["shown"] = doc["shown"][:MOST]
    write_json(d / SHOWN, doc)
    if not doc["shown"]:
        return None
    cut = lambda t: t if len(t) <= 170 else t[:170].rsplit(" ", 1)[0] + " ..."  # noqa: E731
    return ("aiperf: worth a check for this part, not a change to make unseen: " + "; ".join(f"`{x['id']}`{' (needs the user' + chr(39) + 's yes)' if x['asks'] else ''} {cut(x['text']).rstrip('.')}" for x in doc["shown"])
            + ". Take only what a measurement supports, and end with one line `checks:` that says for each name: tried, already set, does not apply, or left and why.")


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
    return L
