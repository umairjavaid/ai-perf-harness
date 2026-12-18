"""The harness must learn the method, not the benchmark's answers.

Benchmark results only show that the harness can do performance work if it was never told the cases. So the
harness (agents, skills, rules, spec, commands, contexts, scripts) must not contain:
- any benchmark case id, or the title or brief of a real-problem case;
- the answer of a real-problem case: its root cause or fix in identifying words (ANSWERS below), unless that case
  is marked "seen" in its case.json, which takes it out of the headline score.
Domain knowledge the harness had before the cases were written (book checklist items such as DataLoader workers,
pinned memory, torch.compile, autocast, avoiding .item()) is not an answer key and is allowed.
A harness fix found by running the benchmark must be a general fix (a method rule, a tool that works for any
workload); it is then checked on cases it was not derived from (bench/README.md, "Improving the harness").
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ["agents", "skills", "rules", "spec", "commands", "contexts", "scripts"]

# Words that name a real-problem case's cause or fix. Matched case-insensitively as whole words.
ANSWERS = {
    "r-blas-threads-cpu-quota": ["OPENBLAS_NUM_THREADS", "OpenBLAS"],
    "r-glibc-malloc-threads": ["MALLOC_ARENA_MAX", "MALLOC_TRIM_THRESHOLD_", "M_TRIM_THRESHOLD"],
    "r-alpine-musl-python": ["musl", "alpine"],
    "r-cmake-default-build": ["CMAKE_BUILD_TYPE"],
    "r-nagle-delayed-ack-rpc": ["TCP_NODELAY", "Nagle", "delayed ACK"],
    "g-torch-fp32-t4": [".half()"],
    "g-cuda-pageable-copies": ["cudaHostRegister", "cudaMallocHost", "cudaHostAlloc"],
    "g-eager-elementwise-chain": [],
    "g-dataloader-defaults": [],
    "g-host-sync-per-step": [],
}


def harness_text():
    for top in HARNESS:
        for p in sorted((ROOT / top).rglob("*")):
            if p.is_file() and p.suffix in (".md", ".json", ".py", ".txt", ".yaml", ".yml", ".sh") and "__pycache__" not in p.parts:
                yield p, p.read_text(errors="replace")


def case_ids():
    ids = set()
    for f in (ROOT / "bench").rglob("*.json"):
        if "runs" in f.parts:
            continue
        try:
            doc = json.loads(f.read_text())
        except (ValueError, UnicodeDecodeError):
            continue
        items = doc if isinstance(doc, list) else [doc]
        for it in items:
            if isinstance(it, dict) and isinstance(it.get("id"), str) and re.fullmatch(r"[a-z]{1,3}-[a-z0-9-]{6,}", it["id"]):
                ids.add(it["id"])
    for d in (ROOT / "bench" / "real" / "cases").iterdir():
        ids.add(d.name)
    return ids


class TestNoCaseLeak(unittest.TestCase):
    def test_every_real_case_has_an_answer_list(self):
        cases = {d.name for d in (ROOT / "bench" / "real" / "cases").iterdir() if d.is_dir()}
        self.assertEqual(cases, set(ANSWERS), "add the new case's answer words to ANSWERS")

    def test_no_case_id_in_the_harness(self):
        ids = case_ids()
        self.assertGreater(len(ids), 20)
        pat = re.compile(r"(?<![\w-])(" + "|".join(map(re.escape, sorted(ids, key=len, reverse=True))) + r")(?![\w-])")
        hits = [(str(p.relative_to(ROOT)), m.group(1)) for p, t in harness_text() for m in pat.finditer(t)]
        self.assertEqual(hits, [], "benchmark case ids in the harness")

    def test_no_real_case_title_brief_or_answer_in_the_harness(self):
        text = list(harness_text())
        for cid, words in ANSWERS.items():
            c = json.loads((ROOT / "bench" / "real" / "cases" / cid / "case.json").read_text())
            if c.get("seen"):
                continue
            needles = [c["title"]] + [s.strip() for s in re.split(r"(?<=[.;])\s", c["brief"]) if len(s.split()) >= 8]
            for p, t in text:
                for n in needles:
                    self.assertNotIn(n.lower(), t.lower(), f"{p}: text of case {cid}")
                for w in words:
                    pat = r"(?<!\w)" + re.escape(w) + (r"(?!\w)" if w[-1].isalnum() or w[-1] == "_" else "")
                    self.assertIsNone(re.search(pat, t, re.I), f"{p.relative_to(ROOT)} names the answer of {cid}: {w}")


if __name__ == "__main__":
    unittest.main()
