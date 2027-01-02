"""Which key takeaway of the book is brought into a `/perf` job, and by what (D-041, spec/takeaways.json). The table for people is docs/KEY_TAKEAWAYS.md."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from . import checklist

SPEC = Path(__file__).resolve().parents[2] / "spec" / "takeaways.json"
SPECIAL = {"superchip-memory": "a superchip", "reduce-in-switch": "switches with SHARP", "direct-storage": "a disk and driver with GPUDirect Storage"}


@lru_cache(maxsize=1)
def load() -> list[dict]:
    return json.loads(SPEC.read_text(encoding="utf-8"))["takeaways"]


def level(x: dict) -> str:
    """ensured: looked for in every job where it applies, and a gap shows. shown: code brings it up when the measurement or the machine points there. known: only in a guide."""
    return "ensured" if x.get("step") or x.get("practice") else "shown" if x.get("item") or x.get("finding") else "known" if x.get("guide") else "left out"


def by(x: dict) -> str:
    """What brings it up, by the names that the record uses."""
    names = {"step": "step", "practice": "practice", "item": "check", "finding": "finding of the machine", "guide": "guide"}
    got = "; ".join(f"{n} {', '.join(f'`{v}`' for v in x[k])}" for k, n in names.items() if x.get(k)) or x.get("left_out", "")
    return f"{got}. Stays there: {x['stays']}" if level(x) == "known" and x.get("stays") else got


def needs(x: dict) -> str:
    """The hardware on which it can be tried for real."""
    if x.get("left_out"):
        return "-"
    items = [i for i in checklist.items() if i["id"] in (x.get("item") or [])]
    if any(i["id"] in SPECIAL for i in items[:1]):
        return SPECIAL[items[0]["id"]]
    most = max(items[:1], key=lambda i: 1, default={"applies_when": {}})["applies_when"]
    return "several machines" if most.get("min_nodes") else "several GPUs" if most.get("min_gpus") else "one GPU" if "nvidia_gpu" in (most.get("needs") or []) else "any machine" if x.get("step") or x.get("practice") else "one GPU or a service" if items else "any machine"


def markdown() -> str:
    rows = load()
    chapters = [x for x in rows if not x["id"].startswith("A.")]
    count = lambda rs, k: sum(level(x) == k for x in rs)  # noqa: E731
    L = ["# Every key takeaway of the book, and what `/perf` does with it", "",
         "Written from spec/takeaways.json with `python3 scripts/perfctl.py takeaways --markdown > docs/KEY_TAKEAWAYS.md`; do not edit it by hand. The lines are in our own words. The source is Chris Fregly, *AI Systems Performance Engineering* (O'Reilly 2025).", "",
         "| Word | Meaning |", "| --- | --- |",
         "| ensured | Looked for in every job where it applies. The record shows it, or says that it is missing or why it does not apply |",
         "| shown | Code brings it to the agent when the largest measured part, the machine or a tool's output points there, at most four at a time and three times in a job. The record says what became of each |",
         "| known | Only in a guide or a role. The agent has to open it |",
         "| left out | Nothing to do in one job; the reason stands beside it |", "",
         f"Of the {len(chapters)} takeaways of the 20 chapters, {count(chapters, 'ensured')} are ensured, {count(chapters, 'shown')} shown, {count(chapters, 'known')} only known and {count(chapters, 'left out')} left out. "
         f"Before D-041 it was {sum(x['before']['level'] == 'ensured' for x in chapters)} ensured, none shown, {sum(x['before']['level'] == 'known' for x in chapters)} only known and {sum(x['before']['level'] == 'nowhere' for x in chapters)} nowhere. "
         f"Of the {len(rows) - len(chapters)} tips of the appendix, {count(rows, 'ensured') - count(chapters, 'ensured')} are ensured, {count(rows, 'shown') - count(chapters, 'shown')} shown, {count(rows, 'known') - count(chapters, 'known')} only known and {count(rows, 'left out') - count(chapters, 'left out')} left out.", "",
         "**What was tested.** That the right lines come up and wrong ones stay away: by script, with made-up output, at least one case for each chapter (tests/test_takeaways.py). The steps were also in sessions with Claude, on CPU programs and simulated systems. That Claude makes good use of what is shown was not tested yet, and nothing here ran on a GPU. The last column says which hardware a real test needs; the project has single GPUs only.", "",
         "**Profilers.** The step `split` accepts any printed sizes of parts, also from timers. After `/perf` a program that uses a GPU gets one real profile before its first change (D-040, `gpuprofile.py`), and that profile also decides which checks are shown first.", "",
         "Where it is in the code: steps in scripts/aiperf/steps.py, practices in scripts/aiperf/practices.py, checks in spec/checklist.json shown by scripts/aiperf/settings.py, findings in scripts/aiperf/hwprobe.py, guides in SCENARIOS.md.", ""]
    chapter = None
    for x in chapters:
        if chapter != (chapter := x["id"].split(".")[0]):
            L += [f"## Chapter {chapter}", "", "| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        b = x["before"]
        L.append(f"| {x['id']} | {x['title']} | {x['when']} | {x.get('tool', '')} | {b['level']}" + (f" (`{b['file']}`)" if b.get("file") else "") + f" | {level(x)} | {by(x)} | {needs(x)} |")
        if x is chapters[-1] or chapters[chapters.index(x) + 1]["id"].split(".")[0] != chapter:
            L.append("")
    L += ["## Appendix", "", "The appendix repeats much of the chapters, so only what brings each tip up is listed.", "", "| No. | Part | Tip | Now | By |", "| --- | --- | --- | --- | --- |"]
    L += [f"| {x['id']} | {x['group']} | {x['title']} | {level(x)} | {by(x)} |" for x in rows if x["id"].startswith("A.")]
    return "\n".join(L)
