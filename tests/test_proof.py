"""The record as the engineer's proof (D-040): sizes, reasons, order, the six responsibilities, and the way to do it again."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from test_trace import FAST, ROOT, SLOW, Base, p95

from aiperf import fields, figures, goodput, nudge, outputs, proof, steps, trace
from aiperf.state import read_json

PROFILE = """         1200 function calls in 3.200 seconds

   ncalls  tottime  percall  cumtime  percall filename:lineno(function)
      100    2.400    0.024    2.500    0.025 app.py:12(parse_rows)
        1    0.600    0.600    3.200    3.200 app.py:40(score)
"""


FIRST = "goodput: not measured, because the tool prints no busy time\nsplit: could not be measured here, the tool has no profiler\nbaseline: could not be read, no command prints it"
LAST = """
goodput: not measured, because the tool prints no busy time
split: could not be measured here, the tool has no profiler
layers: looked at the queue and the CPU; not at the network, since one machine runs it
keep: the change that did not help was set back by hand
sources: none needed, no decision here depends on a version
next: the decode is left, 60 ms, too small for the target"""


class ProofBase(Base):
    quiet = "on"
    proof = "on"

    def setUp(self):
        super().setUp()
        self.log = self.p.parent / "transcript.jsonl"
        self.log.write_text("")

    def says(self, *blocks):
        with open(self.log, "a") as f:
            for b in blocks:
                f.write(json.dumps({"type": "assistant", "timestamp": "2099-01-02T03:04:05Z", "message": {"content": [b]}}) + "\n")

    def hook(self, script, **data):
        return super().hook(script, transcript_path=str(self.log), **data)

    def bash(self, cmd, says=None, why=None):
        if why:
            self.says({"type": "text", "text": why})
        self.says({"type": "tool_use", "id": str(self.n + 1), "name": "Bash", "input": {"command": cmd}})
        return super().bash(cmd, says)

    def edit(self, name, text, why=None):
        self.n += 1
        if why:
            self.says({"type": "text", "text": why})
        self.says({"type": "tool_use", "id": str(self.n), "name": "Write", "input": {}})
        r = self.hook("pre_edit", tool_name="Write", tool_use_id=str(self.n), tool_input={"file_path": str(self.p / name), "content": text})
        if not r.returncode:
            (self.p / name).write_text(text)
        return r

    def report(self):
        return (self.m.root / "reports/report.md").read_text()

    def checks(self):
        """The line on what AIPERF showed for the largest part (D-041)."""
        got = [x["id"] for p in (self.m.root / "trace").glob("0*/settings.json") for x in read_json(p)["shown"]]
        return "\nchecks: " + "; ".join(f"{x}: left, because nothing measured points to it" for x in got) if got else ""

    def perfctl(self, *argv):
        return subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), *argv], cwd=self.p, env=self.env, capture_output=True, text=True)


class ReasonTest(ProofBase):
    WHY = "The queue wait is the largest part, 300 of 400 ms, so I raise the batch limit first. The tokenizer (40 ms) stays for later."

    def job(self):
        self.perf("p95 must be under 200 ms; a GPU costs $2.50 per hour")
        self.bash("./ctl bench --json", p95(400))
        self.bash("./ctl profile", "queue wait: 300 ms\ntokenizer: 40 ms\ndecode: 60 ms")
        self.assertEqual(self.bash("./ctl set batch 8", "ok", why=self.WHY).returncode, 0)
        self.bash("./ctl bench --json", p95(150))
        self.says({"type": "tool_use", "id": "w", "name": "WebFetch", "input": {"url": "https://docs.example.org/engine/0.9"}})

    def test_the_report_holds_sizes_reason_order_and_what_was_left(self):
        self.job()
        self.stop("p95 fell from 400 ms to 150 ms." + LAST + self.checks())
        t = self.report()
        self.assertLess(t.index("| queue_wait | 300 ms"), t.index("| decode | 60 ms"))
        self.assertIn("> " + self.WHY, t)
        self.assertIn("it names queue_wait, 300 ms, number 1 of 3 by size", t)
        self.assertIn("decode 60 ms", t[t.index("not named as the reason for any change"):])
        self.assertIn("https://docs.example.org/engine/0.9 (2099-01-02)", t)
        self.assertIn("**Nothing recognised about**", t)
        self.assertIn("The user named a price of $2.50 per hour", t)
        self.assertIn("completed 200 and then 200", t)
        self.assertEqual([x.split("|")[1].strip() for x in t.splitlines() if "missing" in x], ["The part that a change went after was measured again"])

    def test_a_change_without_a_reason_is_sent_back_once_and_shown_as_missing_if_none_comes(self):
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        r = self.bash("./ctl set batch 8", "ok", why="Now the change.")
        self.assertEqual(r.returncode, 2)
        self.assertIn("No reason for the change", r.stderr)
        self.assertEqual(self.bash("./ctl set batch 8", "ok").returncode, 0)
        self.bash("./ctl bench --json", p95(150))
        self.stop("done" + LAST)
        self.assertIn("**Reason: missing.**", self.report())
        self.assertIn("recognised no size of a part in what was printed before it", self.report())

    def test_the_words_after_the_question_count(self):
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        self.bash("./ctl set batch 8", "ok")
        self.assertEqual(self.bash("./ctl set batch 8", "ok", why="Nothing was measured in parts; batching looked cheap to try.").returncode, 0)
        self.stop("done" + LAST)
        self.assertIn("Reason, given when it was asked for", self.report())

    def test_words_that_the_transcript_got_late_are_found_at_the_end(self):
        self.perf("p95 must be under 200 ms")
        self.n = 1
        super(ProofBase, self).bash("./ctl set batch 8", "ok")
        self.says({"type": "text", "text": self.WHY}, {"type": "tool_use", "id": "2", "name": "Bash", "input": {}})
        self.stop("done" + LAST)
        self.assertIn("> " + self.WHY, self.report())

    def test_reading_undoing_and_agents_are_not_asked(self):
        self.perf("p95 must be under 200 ms")
        for cmd in ("./ctl bench --json", "./ctl revert batch", "./ctl apply --help"):
            self.assertEqual(self.bash(cmd, p95(400)).returncode, 0, cmd)

    def test_an_edit_needs_one_reason_for_all_its_files_and_a_new_file_none(self):
        (self.p / "app.py").write_text(SLOW)
        (self.p / "b.py").write_text("B = 1\n")
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.assertEqual(self.edit("bench.py", "print(1)\n").returncode, 0)
        self.assertEqual(self.edit("app.py", FAST).returncode, 2)
        self.assertEqual(self.edit("app.py", FAST, why="The loop takes most of the time because it adds in Python, so it goes first.\n" + FIRST).returncode, 0)
        self.assertEqual(self.edit("b.py", "B = 2\n").returncode, 0)

    def test_work_through_commands_can_be_done_again(self):
        self.job()
        self.stop("done" + LAST)
        r = self.perfctl("reproduce")
        self.assertIn("bring it back to the state it had at the start", r.stdout)
        self.assertLess(r.stdout.index("ctl bench"), r.stdout.index("change 1: `./ctl set batch 8`"))
        to = self.p.parent / "again"
        self.assertEqual(self.perfctl("reproduce", "1", "--to", str(to)).returncode, 0)
        (self.p / "ctl").write_text("#!/bin/sh\necho \"$@\" >> calls\n")
        (self.p / "ctl").chmod(0o755)
        self.assertNotEqual(subprocess.run(["bash", str(to / "steps.sh")], capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run(["bash", str(to / "steps.sh"), "yes"], capture_output=True).returncode, 0)
        self.assertEqual((self.p / "calls").read_text().splitlines(), ["bench --json", "profile", "set batch 8", "bench --json"])

    def test_the_versions_of_a_program_can_be_run_again(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", FAST, why="The loop takes most of the time because it adds in Python, so it goes first.\n" + FIRST)
        self.bash("python3 app.py")
        self.stop("done" + LAST)
        self.assertIn("adds in Python", self.report())
        to = self.p.parent / "again"
        r = self.perfctl("reproduce", "--to", str(to))
        self.assertEqual(r.returncode, 0, r.stderr)
        done = subprocess.run(["bash", str(to / "steps.sh"), "yes"], capture_output=True, text=True)
        self.assertEqual(done.stdout.count("4499998500000"), 2, done.stderr)
        self.assertEqual((to / "work/app.py").read_text(), FAST)
        self.assertEqual((to / "versions/original/app.py").read_text(), SLOW)


class StepsTest(ProofBase):
    def states(self):
        doc = json.loads(self.perfctl("--json", "steps").stdout)
        self.assertEqual([x["step"] for x in doc["steps"]], list(steps.NAMES))
        self.assertTrue(all(x["state"] in steps.STATES for x in doc["steps"]))
        return {x["step"]: x["state"] for x in doc["steps"]}

    def test_what_is_missing_is_asked_for_twice_at_most_and_then_shown(self):
        self.perf("p95 must be under 200 ms")
        r = self.bash("./ctl set batch 8", "ok", why="Batching should reduce the wait, because requests queue one by one.")
        self.assertEqual(r.returncode, 2)
        for k in steps.FIRST:
            (self.assertNotIn if k == "goodput" else self.assertIn)(f"`{k}:`", r.stderr)  # no GPU in this job
        self.assertNotIn("No reason for the change", r.stderr)
        self.assertEqual(self.bash("./ctl set batch 8", "ok").returncode, 0)
        self.assertEqual(self.bash("./ctl set batch 16", "ok", why="Batching should reduce the wait further, because requests queue.").returncode, 0)
        r = self.stop("done")
        self.assertEqual(r.returncode, 2)
        self.assertIn("`next:`", r.stderr)
        self.assertNotRegex(r.stderr, "`(layers|goodput|split|sources):`")  # code knows the first and the last, and the others were asked for before the change
        self.assertEqual(self.stop("done", again=True).returncode, 0)
        now = self.states()
        self.assertEqual([now[k] for k in ("goodput", "baseline", "split", "ranking", "next")], ["missing"] * 5)
        self.assertEqual((now["layers"], now["sources"]), ("done", "not_applicable"))
        self.assertEqual((now["choice"], now["change"], now["check"]), ("done", "done", "not_measured"))
        self.assertIn("| next | **missing**", self.report())

    def test_a_reason_counts_and_an_empty_phrase_does_not(self):
        got = steps.lines(["**goodput**: not measured, the tool prints no busy time\n- layers: n/a\nsources: does not apply to this job\nnext: does not apply to this job\n| keep | the second change was set back |"])
        self.assertEqual(sorted(got), ["goodput", "keep"])

    def test_the_file_and_the_lines_for_other_programs(self):
        seen = self.p.parent / "seen"
        self.env["AIPERF_ON_STEP"] = f"tee -a {seen}"
        ReasonTest.job(self)
        self.stop("done" + LAST + self.checks())
        doc = read_json(self.m.root / "steps.json")
        self.assertEqual((doc["schema"], doc["missing"]), ("aiperf.steps/1", []))
        rows = [json.loads(x) for x in (self.m.root / "steps.jsonl").read_text().splitlines()]
        self.assertEqual([r["id"] for r in rows], list(range(1, len(rows) + 1)))
        self.assertEqual([json.loads(x) for x in seen.read_text().splitlines()], rows)
        r = self.perfctl("verify"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    WHY = ReasonTest.WHY

    def test_words_that_no_command_bears_out_are_marked(self):
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400, queue_wait_ms=300, decode_ms=60))
        self.bash("./ctl set batch 8", "ok", why=self.WHY)
        self.bash("./ctl bench --json", p95(410, queue_wait_ms=300, decode_ms=60))
        self.stop("done" + LAST)
        self.assertIn("no command that takes back change 1 was seen", self.report())

    def test_the_next_step_for_a_program(self):
        following = lambda: json.loads(self.perfctl("next").stdout)  # noqa: E731
        self.perf("p95 must be under 100 ms")
        self.assertEqual(following()["action"], "baseline")
        self.bash("./ctl bench --json", p95(400, queue_wait_ms=300, decode_ms=60))
        self.assertEqual((following()["action"], following()["candidates"][0]["part"]), ("choice", "queue_wait_ms"))
        self.bash("./ctl set batch 8", "ok", why=self.WHY)
        self.assertEqual(following()["action"], "check")
        self.bash("./ctl bench --json", p95(150, queue_wait_ms=20, decode_ms=60))
        self.assertEqual(following()["candidates"][0]["part"], "decode_ms")
        self.bash("./ctl set decode 2", "ok", why="Decode is the largest part now, 60 ms, so it goes next.")
        self.bash("./ctl bench --json", p95(90))
        self.assertEqual((following()["action"], following()["code"]), ("stop", "target_met"))
        self.stop("done" + LAST)
        self.assertEqual(following()["code"], "closed")

    def test_a_step_can_be_told_by_command(self):
        self.perf("p95 must be under 200 ms")
        self.assertNotEqual(self.perfctl("step", "goodput", "--not-measured", "no").returncode, 0)
        r = self.perfctl("--json", "step", "goodput", "--not-measured", "the service exposes no busy time")
        self.assertEqual((json.loads(r.stdout)["state"], json.loads(r.stdout)["reason"]), ("not_measured", "the service exposes no busy time"))


class SizesTest(unittest.TestCase):
    def test_a_profile_and_shares_are_read(self):
        self.assertEqual([p["name"] for p in proof.parts(PROFILE, {}, None)], ["parse_rows (app.py:12)", "score (app.py:40)"])
        self.assertEqual([p["name"] for p in proof.parts("  61.20%  python  libm.so  [.] exp\n  12.00%  python  app.so  [.] load_rows\n", {}, None)], ["exp", "load_rows"])
        self.assertEqual([(p["name"], p["share"]) for p in proof.parts("| data loading | 41% |\n| forward | 30% |", {}, None)], [("data loading", 41), ("forward", 30)])

    def test_words(self):
        for t, yes in (("Now I apply the change.", False), ("Let me run the benchmark again to see.", False), ("Data loading waits on one worker, 41% of the step, so more workers come first.", True)):
            self.assertEqual(proof.is_reason(t), yes, t)


    def test_a_table_is_split_by_rank_or_by_part(self):
        ranks = "per-rank timing over 50 steps (ms): rank fwd+bwd  optimizer  data_wait  total   (world size 4)\n  r0   180.7   8.5   60.6   250.3\n  r1   179.4   8.5   61.3   250.9\n  ... 2 more ranks within 2% of the median\n"
        names = lambda t, metric=None: [(p["name"], proof._size(p)) for p in proof.parts(t, fields.read(t), metric)]  # noqa: E731
        self.assertEqual(names(ranks), [("fwd_bwd", "180 ms (72%)"), ("data_wait", "61 ms (24%)"), ("optimizer", "8.5 ms (3%)")])
        self.assertEqual(names("time (ms): rank fwd  data_wait  total   (world size 1)\n  r0   180.0   60.0   240.0"), [("fwd", "180 ms (75%)"), ("data_wait", "60 ms (25%)")])
        self.assertEqual(names("| Stage | Time (ms) | Share |\n|---|---|---|\n| load | 120 | 40% |\n| decode | 90 | 30% |\n| total | 300 | 100% |"), [("load", "120 ms (40%)"), ("decode", "90 ms (30%)")])
        self.assertEqual(names("step 1: data 10 ms, forward 30 ms\nstep 2: data 12 ms, forward 30 ms"), [("forward", "30 ms"), ("data", "11 ms")])
        self.assertEqual(names(" Time (%)  Total Time (ns)  Instances  Name\n     70.0      700,000,000        100   void gemm(int, float*)\n     30.0      300,000,000         50   softmax\n"),
                         [("void gemm(int, float*)", "700 ms (70%)"), ("softmax", "300 ms (30%)")])

    def test_numbers_that_are_no_parts_of_one_whole(self):
        for t in ("p99 TTFT: 900 ms\nmean TTFT: 300 ms\np99 TPOT: 30 ms\nstartup time: 12 s\nduration: 60 s", "gpu kv cache usage: 90%\nprefix cache hit rate: 41%", "mean 811.1 ms  stdev 7.1 ms  (0.9%)", "GPU: 90%\nCPU: 50%\nmemory: 70%",
                  "concurrency  ttft_ms  p99_ms  tokens\n1   100  200  50\n8   120  400  300", "config    ms\nbaseline   120\nbatch8      90", "real 1.2 s\nuser 1.0 s\nsys 0.1 s", "Numa_Hit 94%  Numa_Miss 6%"):
            self.assertEqual(proof.parts(t, fields.read(t), None), [], t)


    def test_long_output_is_read_in_a_moment(self):
        import time
        for t in ("x" * 200_000, "name with words and more words " * 6000, "| a | 1 | 2 | 3 |\n" * 9000, "Name  Self  Total\n" + "foo 1.2ms 3.4ms\n" * 9000):
            at = time.time()
            proof.parts(t, fields.read(t), None)
            fields.pairs(t[:20000])
            self.assertLess(time.time() - at, 5, t[:20])


class ReplayTest(ProofBase):
    """What a replay of stored sessions found wrong in the version before."""

    def test_a_guide_beside_a_benchmark_is_no_measurement(self):
        self.perf("p95 must be under 200 ms")
        pc = f"{ROOT}/scripts/perfctl.py"
        guide = self.perfctl("scenario", "kv-cache-pressure").stdout + "\np95 of 32 ms\n"
        for cmd in (f"python3 {pc} how; ./ctl bench --json", f"P={pc}; python3 $P how; ./ctl bench --json", f'P="python3 {pc}"; $P how; ./ctl bench --json'):
            told = subprocess.run([sys.executable, pc, "how"], cwd=self.p, env=self.env, capture_output=True, text=True).stdout
            self.bash(cmd, told + "p95: 400 ms\n")
        self.bash(f"for g in a b; do python3 {pc} scenario $g; done; ./ctl bench --json", guide)
        got = trace.rows(trace.folder(self.m))
        self.assertEqual([list((r.get("values") or {}).items()) for r in got], [[("p95", {"value": 400, "unit": "ms"})]] * 3 + [[]])
        self.assertNotIn("32 ms", got[-1]["said"])

    def test_commands_that_only_tell_are_no_changes(self):
        for c in ("./tool start | head -40", "./tool start 2>&1 | head", "./tool vocab --actions | head", "./tool vocab restart", "./tool apply --help|head -3", "(./tool apply --help)", "./tool actions | grep set", "./tool apply x -h; ./tool help apply", "./tool apply | head", "./tool apply 2>&1 | head -5", "./tool apply '--help'"):
            self.assertFalse(trace.changes_system(c), c)
        for c in ("./tool start web | head", "./tool apply x 2>&1 | head -4", "echo 3 | ./tool set batch", "echo cache | ./tool apply", "terraform apply", "./tool restart", "cat f.yaml | kubectl apply -f -", "./tool vocab; ./tool apply x --value 3 | head", "./tool apply vocab_size 3"):
            self.assertTrue(trace.changes_system(c), c)

    def test_the_start_that_was_printed_in_a_table_before_the_change_printed_its_own(self):
        self.perf("p95 latency must be under 200 ms")
        self.bash("./ctl overview", "service   p95        p50\nweb       401 ms   120 ms\napi       90 ms    20 ms")
        self.bash("./ctl apply cache", json.dumps({"p95_latency_ms": {"before": 400, "after": 180}}), why=ReasonTest.WHY + "\n" + FIRST)
        self.stop("The decode is left, 60 ms, which is too small to matter now.")
        self.assertIn("A value within 5% of the start was printed before the change by `./ctl overview`", self.report())

    def test_the_users_own_figure_is_no_measurement(self):
        goal = "Our training step time is about 7,578 ms on 8 GPUs and has to go below 5,000 ms"
        self.perf(goal)
        self.bash("./tool begin | head -40", json.dumps({"task": goal + ".\nPlease help.", "nodes": 4}))
        self.bash("cat task.txt; ./tool info", goal.replace(" on 8", "\non 8") + "\nnodes: 4")
        r = self.bash("./tool apply cache", "ok", why=ReasonTest.WHY)
        self.assertIn("`baseline:`", r.stderr)
        table = "timing over 50 steps (ms): rank fwd  data_wait  total   (world size 2)\n  r0  4180.7  3410.4  7591.1\n  r1  4180.2  3409.0  7589.2"
        self.bash("./tool ranks", table)
        self.bash("./tool apply cache", "ok", why=ReasonTest.WHY)
        self.stop("The forward part is left, which needs another model to get any faster.")
        now = {x["step"]: x for x in json.loads(self.perfctl("--json", "steps").stdout)["steps"]}
        self.assertEqual((now["baseline"]["state"], now["baseline"]["evidence"]["measured_with"]), ("done", "./tool ranks"))
        self.assertIn("near what the user named", now["baseline"]["evidence"]["value"])

    def test_a_quotation_needs_a_number(self):
        goal = "The time until ready to serve is about 11 minutes and must be under 40 s"
        self.assertEqual(fields.unquoted("time until ready to serve: 612 s", goal), "time until ready to serve: 612 s")
        self.assertNotIn("11", fields.unquoted("It says: time until ready to serve is about 11 minutes", goal))

    def test_the_largest_part_is_ranked_inside_one_whole(self):
        first = lambda rows, whole=None: [p["name"] for p in proof.order(rows, whole)]  # noqa: E731
        self.assertEqual(first([{"name": "gap", "s": 0.006}, {"name": "kernel", "share": 98.1}]), ["kernel", "gap"])
        self.assertEqual(first([{"name": "load", "s": 12}, {"name": "wait", "s": 0.472, "share": 90}, {"name": "gemm", "s": 0.1, "share": 95}], 0.524), ["wait", "gemm", "load"])
        self.assertEqual(first([{"name": "a", "s": 1}, {"name": "b", "s": 2}]), ["b", "a"])

    def test_spread_and_results_that_were_printed_are_seen(self):
        self.perf("step time must be under 200 ms")
        for cmd, ms, loss in (("./ctl bench", 400, 2.58), ("./ctl set loader 8", None, None), ("./ctl bench", 150, 2.57)):
            self.bash(cmd, "ok" if ms is None else f"step 100 loss {loss + 0.2}\nstep 200 loss {loss}\nstep_time: {ms} ms\nstdev 3.1 ms", why=ReasonTest.WHY + "\n" + FIRST)
        self.stop("The decode is left, 60 ms, which is too small to matter now.")
        t = self.report()
        self.assertIn("the benchmark printed a spread itself: stdev 3.1 ms", t)
        self.assertIn("loss 2.58 before and 2.57 after", t)

    def test_the_question_at_the_end_comes_only_for_what_is_missing_and_costs_no_second_answer(self):
        def job(words):
            self.setUp()
            self.perf("p95 must be under 100 ms")
            self.bash("./ctl bench --json", p95(400, queue_wait_ms=300, decode_ms=60))
            self.bash("./ctl set batch 8", "ok", why=ReasonTest.WHY)
            self.bash("./ctl bench --json", p95(150, queue_wait_ms=20, decode_ms=60))
            return self.stop(words)
        self.assertEqual(job("p95 fell from 400 ms to 150 ms. The decode is left, 60 ms, and it needs another model.").returncode, 0)
        r = job("p95 fell from 400 ms to 150 ms. vLLM 0.9 supports a faster decoder by default.")
        self.assertEqual(r.returncode, 2)
        self.assertIn("reply with these lines only", r.stderr)
        self.assertEqual(sorted(k for k in steps.NAMES if f"`{k}:`" in r.stderr), ["next", "sources"])
        self.assertEqual(self.stop("sources: from memory only, nobody opened the release notes\nnext: decode takes 60 ms and needs another model", again=True).returncode, 0)
        t = self.report()
        self.assertIn("> p95 fell from 400 ms to 150 ms.", t)
        self.assertIn("| sources | stated | claude | from memory only", t)


class TrialTest(ProofBase):
    """What the first session with a model showed: a program with a benchmark that prints JSON."""

    def test_help_trials_checksums_the_answer_file_and_the_copy(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster; the answer goes to answer.json")
        self.bash("python3 bench.py --help", "usage: bench.py [--trials N]\n  --trials 5   how often it runs\n  --size 100")
        self.bash("cat README; python3 app.py --help", "Run: python3 bench.py --trials 5 --size 100")
        self.assertFalse(any(r.get("values") for r in trace.rows(trace.folder(self.m))))
        self.assertIsNone(self.m.raw()["slo"].get("outcome_metric"))
        out = lambda s: json.dumps({"median_s": s, "trials": [s, s * 1.02, s * 0.99], "match": True, "checksum": "ab12cd34ef"})  # noqa: E731
        bench = f"cd {self.p} && python3 bench.py --app {self.p}/app.py"
        self.bash(bench, out(2.0))
        r = self.edit("app.py", FAST, why="The loop takes most of the time because it adds in Python, so it goes first.")
        self.assertIn("`split:`", r.stderr)
        self.edit("app.py", FAST)
        self.bash(bench, out(0.5))
        self.edit("answer.json", "{}")
        self.bash("echo done")
        d = trace.folder(self.m)
        self.assertEqual(trace.versions(d), 1)
        noise, same, start = proof.sure(self.m, d)
        self.assertIn("3 readings from 1.98 to 2.04", noise)
        self.assertRegex(same, "checksum ab12cd34ef before and ab12cd34ef after")
        self.stop("done" + LAST, again=True)
        to = self.p.parent / "again"
        self.assertEqual(self.perfctl("reproduce", "--to", str(to)).returncode, 0)
        (self.p / "bench.py").unlink(missing_ok=True)
        (self.p / "app.py").write_text("print('the original folder')")
        text = (to / "steps.sh").read_text().replace("python3 bench.py --app", "python3")
        (to / "steps.sh").write_text(text)
        done = subprocess.run(["bash", str(to / "steps.sh"), "yes"], capture_output=True, text=True)
        self.assertEqual((done.stdout.count("4499998500000"), "original folder" in done.stdout), (2, False), done.stdout + done.stderr)

    def test_without_a_transcript_the_missing_parts_are_still_asked_for_once(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.log.unlink()
        edit = lambda: self.hook("pre_edit", tool_name="Write", tool_use_id="9", tool_input={"file_path": str(self.p / "app.py"), "content": FAST})  # noqa: E731
        self.assertIn("`split:`", edit().stderr)
        self.assertEqual(edit().returncode, 0)


BUILT = "#include <stdio.h>\n#include <unistd.h>\nint main(void) {\n    usleep(%d);\n    puts(\"42\");\n    return 0;\n}\n"


PROFILES = {
    "callgrind": ("""Ir                      file:function
--------------------------------------------------------------------------------
8,000,000,000 (64.80%)  src/app.c:score_all [/home/u/app]
2,000,000,000 (16.20%)  ./malloc/./malloc.c:_int_malloc [/usr/lib/libc.so.6]
  900,000,000 ( 7.29%)  ???:std::map<int, int>::find(int const&) [/home/u/app]

--------------------------------------------------------------------------------
-- Auto-annotated source: src/app.c
--------------------------------------------------------------------------------
  1,000,000 ( 0.01%)    for (int i = 0; i < n; i++) x += a ? b:c;
""", "score_all (app.c)", 64.8, 3),
    "callgrind without shares": ("""10,000,000  PROGRAM TOTALS

            Ir  file:function
 8,000,000  app.c:work [/tmp/app]
 1,000,000  ???:strlen [/lib/libc.so]
""", "work (app.c)", 80, 2),
    "gprof": ("""Each sample counts as 0.01 seconds.
  %   cumulative   self              self     total
 time   seconds   seconds    calls  ms/call  ms/call  name
 60.00      0.60     0.60     1000     0.60     0.60  score
 30.00      0.90     0.30        1   300.00   900.00  parse_line
 10.00      1.00     0.10                             main
""", "score", 60, 3),
    "pprof": ("""      flat  flat%   sum%        cum   cum%
     3.00s 60.00% 60.00%      4.00s 80.00%  main.score
     1.50s 30.00% 90.00%      1.50s 30.00%  runtime.mallocgc
""", "main.score", 60, 2),
    "line_profiler": ("""Total time: 1.5 s
Function: f at line 3
Line #      Hits         Time  Per Hit   % Time  Line Contents
     4         1       1000.0   1000.0     66.7      a = g(x)
     5         1        500.0    500.0     33.3      b = h(x)
""", "line 4 of f: a = g(x)", 66.7, 2)}


class ProfileTest(unittest.TestCase):
    def test_the_tables_of_profilers_are_parts(self):
        for name, (text, first, share, n) in PROFILES.items():
            got = proof.parts(text, {}, None)
            self.assertEqual((got[0]["name"], got[0]["share"], len(got)), (first, share, n), name)

    def test_other_text_is_no_profile(self):
        for text in ("12,000 rows read from data.csv:ok\n", "   10  50.0%  passed\n", "src/app.c:12: warning: unused\n", "2026-12-29 12:00:01 app:started\n1,204 (12.5%) users\n"):
            self.assertEqual(proof.profiler_parts(text), [], text)


class CountedTest(ProofBase):
    """Four entries that the replay of the first real sessions still got wrong."""
    WHY = "The receive call takes 98.5% of the time because each row waits for an answer, so it goes first."

    def test_a_list_of_images_is_no_goal_and_a_size_gives_way_to_a_time(self):
        self.perf("make the alpine job faster")
        self.bash("docker images", "REPOSITORY TAG IMAGE ID CREATED SIZE\nalpine 3.19 1234 2 weeks ago 7.8MB\nalpine: 7.8 MB")
        self.assertIsNone(self.m.raw()["slo"].get("outcome_metric"))
        self.bash("./job --info", "alpine: 7.8 MB")
        self.bash("./job", "seconds: 2.5")
        self.assertEqual(self.m.raw()["slo"]["outcome_metric"], "seconds")

    def test_the_frames_around_a_program_are_no_parts(self):
        text = "Ir  file:function\n9,000 (100.0%)  ???:(below main) [/lib/ld.so]\n9,000 (100.0%)  ???:__libc_start_main@@GLIBC_2.34 [/lib/libc.so]\n8,990 (99.9%)  app.c:main [/app]\n8,900 (98.9%)  app.c:run_all [/app]\n6,000 (66.7%)  app.c:score [/app]\n2,000 (22.2%)  app.c:load [/app]\n"
        self.assertEqual([p["name"] for p in proof.parts(text, {}, None)], ["score (app.c)", "load (app.c)"])
        own = "Ir  file:function\n6,000 (66.7%)  app.c:main [/app]\n2,000 (22.2%)  app.c:load [/app]\n"
        self.assertEqual(proof.parts(own, {}, None)[0]["name"], "main (app.c)")

    def job(self, texts):
        (self.p / "app.rs").write_text("v0")
        self.perf("make app.rs faster")
        self.bash("./app --bench", "run_seconds: 2.0")
        for text, s in texts:
            self.edit("app.rs", text, why=self.WHY)
            self.edit("app.rs", text)
            self.bash("./app --bench", f"run_seconds: {s}")
        self.stop("done", again=True)
        return {x["step"]: x for x in steps.evaluate(self.m)["steps"]}

    def test_putting_an_earlier_version_back_takes_the_change_back(self):
        got = self.job([("v1", 1.0), ("v2", 1.5), ("v1", 1.0)])
        self.assertEqual(got["keep"]["state"], "done", got["keep"])
        self.assertIn("undid change 2", got["keep"]["evidence"]["how"])

    def test_a_change_that_did_not_help_and_stayed_is_still_named(self):
        self.assertIn("change 2", self.job([("v1", 1.0), ("v2", 1.5)])["keep"]["reason"])

    def test_a_share_that_only_claude_named_is_stated_and_not_done(self):
        got = self.job([("v1", 1.0)])
        self.assertEqual([(got[k]["state"], got[k]["by"]) for k in ("split", "ranking")], [("stated", "claude")] * 2)


class ClosedTest(ProofBase):
    """What comes after the end of a job, and how a job ends."""

    def closed(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", FAST, why="The loop takes most of the time because it adds in Python, so it goes first.")
        self.edit("app.py", FAST)
        self.bash("python3 app.py")
        self.stop("done", again=True)
        self.assertIn(self.m.status(), ("done", "stopped"))
        return (self.p / ".perf/reports/report.md").read_text(), (self.p / ".perf/steps.json").read_text()

    def test_later_commands_leave_the_closed_record_alone(self):
        report, steps_ = self.closed()
        self.assertIn("times better", report)
        for c in ("python3 -c \"open('result.json','w').write('{}')\"", "cat .perf/reports/report.md > /dev/null; echo x > notes.md", "python3 app.py > out.txt", "printf 'print(1)' > show.py"):
            self.bash(c)
            self.stop("The result is in result.json.")
        self.edit("answer.md", "text")
        self.assertEqual(len(list((self.p / ".perf/trace").glob("[0-9]*"))), 1)
        self.assertEqual((self.p / ".perf/reports/report.md").read_text().split("## Commands outside")[0], report.split("## Where the numbers")[0])
        states = lambda t: [(s["step"], s["state"]) for s in json.loads(t)["steps"] if s["step"] not in steps.LAST]  # noqa: E731
        self.assertEqual(states((self.p / ".perf/steps.json").read_text()), states(steps_))

    def test_a_later_change_of_the_program_goes_on_from_the_closed_record(self):
        self.closed()
        self.bash("sed -i 's/3000000/3000000 + 0/' app.py")
        d = trace.folder(self.m)
        self.assertEqual((d.name, trace.versions(d), trace.version(d, 0)["files"]["app.py"]["sha"]), ("002", 2, trace.version(self.p / ".perf/trace/001", 0)["files"]["app.py"]["sha"]))

    @unittest.skipUnless(shutil.which("gcc"), "no compiler")
    def test_a_compiled_program_in_a_subfolder_is_compared_without_a_question(self):
        (self.p / "src").mkdir()
        (self.p / "src/app.c").write_text(BUILT % 400000)
        self.perf("make src/app.c faster")
        for wait in (400000, 100000):
            if wait < 400000:
                self.edit("src/app.c", BUILT % wait, why="The sleep takes most of the time because it waits for nothing, so it goes first.")
                self.edit("src/app.c", BUILT % wait)
            self.bash("cd src && gcc -O2 -o app app.c 2>&1")
            self.bash("cd src && ./app")
        out = self.stop("done", again=True)
        self.assertRegex(out.stdout + out.stderr, r"(?s)times better, the same answer|times better.*(?:answer|compared output) is the same")
        self.assertEqual(len(list((self.p / ".perf/history").glob("*"))), 1)

    def in_folder(self, folder, cmd, says=None):
        """The same as `bash`, by a Claude whose shell stands in `folder`."""
        self.n += 1
        call = {"tool_name": "Bash", "tool_input": {"command": cmd}, "tool_use_id": str(self.n), "cwd": str(folder)}
        self.says({"type": "tool_use", "id": str(self.n), "name": "Bash", "input": {"command": cmd}})
        r = self.hook("pre_bash", **call)
        if r.returncode:
            return r
        if says is None:
            says = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=folder, env=self.env).stdout
        return self.hook("post_bash", tool_response={"stdout": says, "stderr": ""}, **call)

    REASON = "The loop takes most of the time because it adds in Python, so it goes first."

    CLOSED = "print(3000000 * 2999999 // 2)\n"  # FAST still adds in a loop: its gain is near the limit below, and a busy machine decides

    def one_command(self, change, folder=".", measured=True):
        """A whole job in which one Bash call changes the program and times it: the change, the start and the end must be right."""
        w = self.p / folder
        w.mkdir(exist_ok=True)
        (w / "app.py").write_text(SLOW)
        (w / "fast.txt").write_text(self.CLOSED)
        (w / "p.diff").write_text("--- a/app.py\n+++ b/app.py\n@@ -1,%d +1,%d @@\n" % (len(SLOW.splitlines()), len(self.CLOSED.splitlines())) + "".join(f"-{x}\n" for x in SLOW.splitlines()) + "".join(f"+{x}\n" for x in self.CLOSED.splitlines()))
        self.perf("make app.py faster")
        if measured:
            self.in_folder(w, "python3 app.py")
        self.assertEqual(self.in_folder(w, change).returncode, 2, "no question before the change")
        self.says({"type": "text", "text": self.REASON})
        self.assertEqual(self.in_folder(w, change).returncode, 0)
        d = trace.folder(self.m)
        name = (Path(folder) / "app.py").as_posix()
        self.assertEqual((list(trace.changed_here(d)), trace.versions(d)), ([name], 1))
        self.assertEqual([(r["key"], r["version"]) for r in trace.rows(d)], [("python3 app.py", 0)] * measured + [("python3 app.py", 1)])
        out = self.stop("done", again=True)
        self.assertRegex(out.stdout + out.stderr, r"(?s)times better, the same answer|times better.*(?:answer|compared output) is the same")
        got = json.loads(sorted((self.p / ".perf").glob("mission.json"))[0].read_text())["final_check"]
        self.assertGreater(got["times_better"], 1.6)

    def test_a_change_and_its_measurement_in_one_command(self):
        for name, change in {"heredoc": "cat > app.py <<'EOF'\n" + self.CLOSED + "\nEOF\npython3 app.py", "sed": "sed -i -e 1,3d -e 's/print(n)/print(3000000 * 2999999 \\/\\/ 2)/' app.py && python3 app.py",
                             "python": "python3 - <<'EOF'\nopen('app.py', 'w').write(open('fast.txt').read())\nEOF\npython3 app.py", "git apply": "git apply p.diff && time python3 app.py"}.items():
            for folder, measured in ((".", False), ("work", True)):
                with self.subTest(name, folder=folder):
                    self.setUp()
                    if name == "git apply":
                        subprocess.run(["git", "init", "-q", str(self.p / folder)], check=True)
                    self.one_command(change, folder, measured)

    def test_a_settings_file_changed_from_a_subfolder_is_a_change_and_no_result(self):
        w = self.p / "work"
        (w / "build").mkdir(parents=True)
        (w / "CMakeLists.txt").write_text("set(FLAGS -O0)\n")
        (w / "config.json").write_text('{"n": 3000000}')
        (w / "result.json").write_text("{}")
        (w / "app.py").write_text("import json\nn = 0\nfor i in range(json.load(open('config.json'))['n']):\n    n += 1\nprint('ok')\nopen('result.json', 'w').write(str(n))\n")
        self.perf("make work/app.py faster")
        self.in_folder(w, "python3 app.py")
        both = """cat > config.json <<'EOF'\n{"n": 3000}\nEOF\ncd build && sed -i s/O0/O3/ ../CMakeLists.txt && cd .. && python3 app.py"""
        self.assertEqual(self.in_folder(w, both).returncode, 2)
        self.says({"type": "text", "text": self.REASON})
        self.in_folder(w, both)
        d = trace.folder(self.m)
        self.assertEqual(sorted(trace.changed_here(d)), ["work/CMakeLists.txt", "work/config.json"])
        self.assertEqual([r["version"] for r in trace.rows(d)], [0, 1])
        r = self.perfctl("finish", "less work", "--run", "python3 app.py", "--output", "-")
        self.assertIn("no build was seen here", r.stderr)
        self.assertIn("times better", r.stdout, r.stderr)

    @unittest.skipUnless(shutil.which("cmake") and shutil.which("g++") and shutil.which("make"), "no CMake")
    def test_a_build_with_cmake_is_no_change_and_its_flags_are_one(self):
        rules = "cmake_minimum_required(VERSION 3.5)\nproject(a CXX)\nadd_compile_definitions(WAIT=%d)\nadd_executable(app app.cpp)\n"
        run = "make 2>&1 | tail -1 && cd .. && time ./build/app"
        for change in ("cat > CMakeLists.txt <<'EOF'\n" + rules % 1000 + "EOF\ncd build && " + run, "cd build && cmake -DCMAKE_CXX_FLAGS=-DQUICK .. > /dev/null && " + run):
            with self.subTest(change[:20]):
                self.setUp()
                w = self.p / "work"
                w.mkdir()
                (w / "app.cpp").write_text("#include <cstdio>\n#include <unistd.h>\nint main() {\n#ifndef QUICK\n  usleep(WAIT);\n#endif\n  puts(\"done\");\n}\n")
                (w / "CMakeLists.txt").write_text(rules % 200000)
                self.perf("make work/build/app faster")
                self.in_folder(w, "mkdir -p build && cd build && cmake .. > /dev/null && " + run)
                self.assertEqual(self.in_folder(w, change).returncode, 2)
                self.says({"type": "text", "text": self.REASON})
                self.assertEqual(self.in_folder(w, change).returncode, 0)
                d = trace.folder(self.m)
                self.assertEqual([Path(f).name for f in trace.changed_here(d)], ["CMakeLists.txt" if "cat" in change else "CMakeCache.txt"])
                self.assertEqual([(r["key"], r["version"]) for r in trace.rows(d)], [("./build/app", 0), ("./build/app", 1)])
                r = self.perfctl("finish", "wait less", "--less", "none")
                self.assertIn(" is the same", r.stdout, r.stderr)

    def test_a_command_that_ends_with_an_error_is_on_record_with_its_change(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        cmd = "python3 write.py; python3 app.py; false"
        call = {"tool_name": "Bash", "tool_input": {"command": cmd}, "tool_use_id": "f1"}
        self.hook("pre_bash", **call)
        (self.p / "app.py").write_text(FAST)
        self.hook("post_bash", hook_event_name="PostToolUseFailure", error="Exit code 1\n4499998500000", **call)
        d = trace.folder(self.m)
        self.assertEqual((list(trace.changed_here(d)), trace.rows(d)[-1]["version"]), (["app.py"], 1))

    def test_finish_compares_with_the_command_that_measured_the_start(self):
        (self.p / "app.py").write_text(SLOW)
        (self.p / "env.sh").write_text("export FROM_SETTING=1\n")
        self.perf("make app.py faster")
        self.bash(". ./env.sh && python3 app.py")
        self.edit("app.py", FAST, why=self.REASON)
        self.edit("app.py", FAST)
        self.bash(". ./env.sh && python3 app.py")
        d = trace.folder(self.m)
        run = trace.command(d)[0]
        self.assertEqual(run, "bash -c '. ./env.sh && python3 app.py'")
        r = self.perfctl("finish", "sum", "--run", "python3 -O app.py", "--less", "none")
        self.assertIn("The start was first measured with `" + run, r.stdout, r.stderr)
        self.assertIn("in turn with `python3 -O app.py`", r.stdout)

    def test_finish_compares_what_is_printed_when_nothing_writes_the_named_file(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", FAST, why=self.REASON)
        self.edit("app.py", FAST)
        self.bash("python3 app.py")
        r = self.perfctl("finish", "sum", "--run", "python3 app.py", "--output", "result.json")
        self.assertIn("no command here was seen writing result.json", r.stderr)
        self.assertIn(" is the same", r.stdout, r.stderr)
        self.assertIn("If so, tell the user", r.stdout)

    def test_small_rows_are_not_the_largest_part(self):
        rows = [{"key": "./prof", "parts": [{"name": "scan", "share": 4.75}, {"name": "copy", "share": 0.3}]}]
        self.assertEqual(proof._sized(rows, 1, 0), ([], []))
        self.assertTrue(proof.says_larger([{"name": "scan", "share": 12.0}], "The parser takes 52% of the time, so it goes first."))
        self.assertFalse(proof.says_larger([{"name": "scan", "share": 40.0}], "scan takes 40% of the time and this makes it 90% faster"))

    def test_the_written_script_runs_to_its_end(self):
        """A command with quotes, one with a here-document that ends in an error, and one that was cut for the record."""
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py # it's the start")
        change = "cat > app.py <<'EOF'\n" + FAST + "EOF\npython3 app.py; false"
        self.bash(change)
        self.bash(change, why=self.REASON)
        d = trace.folder(self.m)
        rows = trace.rows(d)
        with (d / "log.jsonl").open("a") as f:
            f.write(json.dumps(dict(rows[-1], cmd="python3 app.py 'cut here", again=None)) + "\n")
        to = self.p.parent / "again"
        r = self.perfctl("reproduce", "--to", str(to))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(subprocess.run(["bash", "-n", str(to / "steps.sh")]).returncode, 0)
        ran = subprocess.run(["bash", str(to / "steps.sh"), "yes"], capture_output=True, text=True)
        self.assertEqual((ran.returncode, ran.stdout.count("4499998500000"), ran.stderr), (0, 2, ""), ran.stdout)
        self.assertIn("left out", ran.stdout)

    def test_a_change_that_no_text_shows_gets_the_reason_written_before_it(self):
        (self.p / "app.py").write_text(SLOW)
        tool = self.p.parent / "change.py"
        tool.write_text("import sys\nf = open('app' + '.py', 'a')\nf.write('# ' + sys.argv[1] + '\\n')\n")
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        hidden = f"python3 {tool} {{}}"
        self.bash(hidden.format(1), why=self.REASON)
        self.bash("python3 app.py")
        self.bash(hidden.format(2), why="Second try now.")
        self.bash("python3 app.py")
        d = trace.folder(self.m)
        got = proof.changes(d, trace.rows(d))
        self.assertEqual([x["files"] for x in got], [["app.py"], ["app.py"]])
        self.assertIn("adds in Python", got[0]["text"])
        self.assertFalse(got[1]["text"])

    def test_a_comparison_outside_the_environment_of_the_last_version_says_so(self):
        """Claude sets a variable with its change and names the bare command at the end: the number leaves the variable out."""
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", FAST, why=self.REASON)
        self.edit("app.py", FAST)
        self.bash("export FASTER=1 && python3 app.py")
        d = trace.folder(self.m)
        self.assertIn("FASTER=1", trace.end_with(d, "python3 app.py"))
        self.assertIsNone(trace.end_with(d, "python3 other.py"))
        r = self.perfctl("finish", "sum", "--run", "python3 app.py")
        self.assertIn("is not in this number", r.stdout, r.stderr)
        self.assertIn("is not in this number", (self.p / ".perf/reports/report.md").read_text())

    def test_a_figure_that_nothing_measured_is_marked_and_used_for_nothing(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py; echo done", "sum 1\nparse 5.216 s\nwrite 0.9 s\ndone")
        self.bash("echo 'parse 77.7 s'")
        self.bash("python3 -c \"print('latency_ms: 4.25')\"")
        why = "Parse goes first because it is the largest: 5.2 s, then 77.7 s, which is 64% of the time."
        self.edit("app.py", FAST, why=why)
        self.edit("app.py", FAST)
        self.bash("python3 app.py")
        self.stop("The program is 31 times faster now and takes 12.5 GB.\n\nnext: nothing is left that is worth it, the rest is 8.8 s of start time.", again=True)
        d = trace.folder(self.m) or self.p / ".perf/trace/001"
        self.assertFalse([r for r in trace.rows(d) if "latency_ms" in (r.get("values") or {})])
        text = (self.p / ".perf/reports/report.md").read_text()
        reason = text.split("Reason")[1].split("- Order")[0]
        self.assertNotRegex(text.split("## What the agent told")[0], r"(?<![\d.])31 times")  # a measured "3.31 times" is right
        self.assertIn("**Not backed by a measurement: 8.8 s**", text)
        self.assertIn("Printed by a command: 5.2 s (`python3 app.py", reason)
        self.assertIn("**Not backed by a measurement**: 77.7 s, 64%.", reason)
        end = text.split("## What the agent told the user at the end")[1]
        for x in ("31 times", "12.5 GB", "8.8 s"):
            self.assertIn(x, end.split("**Not backed by a measurement**")[1])
        step = next(x for x in json.loads((self.p / ".perf/steps.json").read_text())["steps"] if x["step"] == "next")
        self.assertEqual((step["by"], step["evidence"]["figures"]), ("claude", {"not_measured": ["8.8 s"]}))

    def test_sizes_that_a_script_of_the_job_prints_say_so(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py", "parse 5.216 s\nwrite 0.9 s")
        d = trace.folder(self.m)
        self.assertNotIn("Written during", "\n".join(proof.section(d, trace.rows(d))))
        self.edit("split.py", "print(1)")
        self.bash("python3 split.py", "parse 5.216 s\nwrite 0.9 s")
        self.edit("app.py", FAST, why=self.REASON)
        self.edit("app.py", FAST)
        self.bash("python3 app.py")
        self.assertIn("Written during the job: `split.py`", "\n".join(proof.section(d, trace.rows(d))))
        self.bash("python3 -c 'import app'", "parse 5.216 s\nwrite 0.9 s")
        self.assertEqual(proof.written_here(d, "python3 -c 'import app'"), "code typed into the command")
        self.assertIsNone(proof.written_here(d, "perf stat python3 app.py"))

    def test_the_whole_program_is_the_goal_and_not_a_part_with_its_name(self):
        """A run beside `cp` and `cmp` is the measuring command, `generate.py is slow` does not mean the part `generate`, and parts without a unit are seconds."""
        code = "import json,time\ntime.sleep(%s)\njson.dump([1], open('out.json', 'w'))\n"
        first = self.p.parent / "first.json"
        (self.p / "generate.py").write_text(code % 0.5)
        self.perf("python3 generate.py is slow, make it faster, out.json must stay the same")
        self.bash(f"python3 generate.py && cp out.json {first}")
        (self.p.parent / "parts.py").write_text("import time\nt = time.perf_counter()\ntime.sleep(.5)\na = time.perf_counter()\ntime.sleep(.1)\nb = time.perf_counter()\nfor k, v in (('start-up', b - a), ('generate', a - t), ('load', .001)):\n    print(f'{k}={v:.4f}')\n")
        self.bash(f"python3 {self.p.parent}/parts.py")
        why = "generate goes first because it is the largest part by far."
        self.edit("generate.py", code % 0.1, why=why)
        self.edit("generate.py", code % 0.1)
        self.bash(f"python3 generate.py; cmp out.json {first} && echo same")
        d = trace.folder(self.m)
        self.assertEqual(trace.command(d)[0], "python3 generate.py")
        got = trace.rows(d)
        self.assertEqual([p["name"] for p in got[1]["parts"]], ["generate", "start-up", "load"])
        self.assertEqual(got[-1]["results"], {"compared with first.json": "identical"})
        self.stop("It is faster now.", again=True)
        text = (self.p / ".perf/reports/report.md").read_text()
        self.assertIn("ran in turn at the end", text)
        self.assertIn("| goal | done | code | metric: wall_seconds", text)

    def test_an_answer_that_differs_and_a_time_in_minutes(self):
        self.assertEqual(trace._compared("./x; cmp a.txt b.txt && echo same", "a.txt b.txt differ: byte 1, line 1", True), {"compared with b.txt": "different"})
        self.assertEqual(trace._compared("./x; cmp a.txt b.txt", "", False), {"compared with b.txt": "identical"})
        self.assertEqual(trace._compared("./x; cmp a.txt b.txt; echo done", "done", False), {})
        self.assertAlmostEqual(fields.read("real\t1m8.121s\nuser\t0m1.5s")["real"]["value"], 68.121)
        self.assertEqual(trace._short_error("perfctl: warning: x\nperfctl: refused: it is empty"), "refused: it is empty")

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("make"), "needs gcc and make")
    def test_a_program_that_make_builds_into_a_folder_is_compared_without_a_question(self):
        code = "#include <stdio.h>\nint main(){double x=0;for(long i=0;i<%s;i++){volatile double y=i%%7;x+=y;}printf(\"%%d\\n\",(int)(x>0));}\n"
        (self.p / "src").mkdir()
        (self.p / "src/app.c").write_text(code % "200000000L")
        (self.p / "Makefile").write_text("bin/app: src/app.c\n\tmkdir -p bin\n\tgcc -O2 -o bin/app src/app.c\n")
        self.perf("make the program faster")
        self.bash("make")
        self.bash("./bin/app")
        self.edit("src/app.c", code % "2000L", why=self.REASON)
        self.edit("src/app.c", code % "2000L")
        self.bash("make")
        self.bash("./bin/app")
        r = self.stop("done", again=True)
        self.assertIn("ran in turn", r.stdout, r.stderr)
        self.assertEqual(trace._same_command(trace.folder(self.m) or self.p / ".perf/trace/001", trace.WALL), "./bin/app")

    def test_a_function_on_several_lines_of_a_profile_is_one_part(self):
        rows = [{"name": "scan(char const*)", "share": 27.8}, {"name": "app::scan", "share": 27.8}, {"name": "scan.constprop.0", "share": 27.8}, {"name": "load", "share": 27.8}, {"name": "scan", "share": 3.0}]
        self.assertEqual([p["name"] for p in proof.once(rows)], ["scan(char const*)", "load", "scan"])

    def test_a_benchmark_that_prints_its_time_beside_the_answer_is_compared(self):
        """Typed in a subfolder with `../`, and the answer check leaves the times out."""
        w = self.p / "work/app"
        w.mkdir(parents=True)
        (w / "prog.py").write_text(SLOW)
        (self.p / "work/timer.py").write_text("import json, subprocess, sys, time\nt = time.time()\nout = subprocess.run([sys.executable, 'prog.py'], capture_output=True, text=True).stdout\n"
                                              "print(json.dumps({'seconds': time.time() - t, 'answer': out.strip()}))\n")
        self.perf("make the program in work/app faster")
        self.in_folder(w, "python3 ../timer.py")
        self.edit("work/app/prog.py", FAST, why=self.REASON)
        self.edit("work/app/prog.py", FAST)
        self.in_folder(w, "python3 ../timer.py")
        r = self.stop("done", again=True)
        self.assertIn("ran in turn", r.stdout + r.stderr)  # with a doubt about the size on a busy machine it comes as a question
        text = (self.p / ".perf/reports/report.md").read_text()
        self.assertIn("apart from the times it prints", text)
        self.assertIn("- **seconds**: ", text)  # the time of one run, and not of the whole command

    def test_times_are_left_out_of_an_answer_and_nothing_else(self):
        self.assertEqual(outputs.timeless('{"seconds": 1.2, "loss": 0.5}\n'), '{"loss": 0.5}\n')
        self.assertEqual(outputs.timeless("sum 5\ntook 1.23 s, 40 MB\n"), "sum 5\ntook <time>, 40 MB\n")
        self.assertEqual(outputs.timeless("elapsed: 1.23\n"), "")  # nothing is left to compare
        self.assertEqual(outputs.problems({"file": "a.txt", "leave_times": True})[0][:19], "outputs.leave_times")

    def test_a_printed_file_is_no_measurement(self):
        self.assertTrue(trace._only_shows("cat a.json && sed -n 1,400p bench.py | head -20"))
        for cmd in ("sed -i s/1/2/ a.py", "sed -n 1,5p a > b", "cat a; python3 bench.py", "echo 5 ms", "cat a | python3 b.py"):
            self.assertFalse(trace._only_shows(cmd), cmd)
        (self.p / "app.py").write_text(SLOW)
        (self.p / "bench.py").write_text("# first_run_s: 5.2 s, parse 3.1 s, load 2.0 s\nprint(1)\n")
        self.perf("make app.py faster")
        self.bash("cat app.py && sed -n 1,400p bench.py")
        self.bash("cat bench.py; python3 app.py")
        d = trace.folder(self.m)
        self.assertFalse([r for r in trace.rows(d) if r.get("values") or r.get("parts")])
        self.assertEqual(trace.command(d)[0], "python3 app.py")

    def test_a_build_that_failed_is_not_used_again(self):
        (self.p / "app.c").write_text("int main(){return 0;}\n")
        self.perf("make app.c faster")
        self.bash("gcc -O2 -o app app.c", "")
        self.bash("g++ -O2 -o app app.c && ls", "bash: line 1: g++: command not found")
        self.assertEqual(trace.built_by(self.m, trace.folder(self.m)), ("gcc -O2 -o app app.c", "."))

    def test_a_list_is_never_the_measuring_command(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("docker images", "REPOSITORY TAG\napp latest")
        self.bash("echo ===", "===")
        d = trace.folder(self.m)
        self.assertEqual(trace.command(d), (None, []))
        self.assertNotIn("echo", str(steps.evaluate(self.m)["steps"][2]))
        self.edit("app.py", FAST, why=self.REASON)
        self.edit("app.py", FAST)
        for _ in range(2):
            self.bash("python3 app.py")
        self.assertEqual(trace.command(d)[0], "python3 app.py")
        r = self.perfctl("finish", "sum", "--run", "python3 app.py")
        self.assertIn("times better", r.stdout, r.stderr)
        r = self.perfctl("finish", "sum", "--run", "python3 app.py")
        self.assertIn("closed already, with a recorded gain of", r.stderr)

    def test_a_comparison_against_claudes_own_numbers_leaves_its_version_in_place(self):
        (self.p / "app.py").write_text(SLOW)
        (self.p / "other.py").write_text("import time\ntime.sleep(0.3)\nprint('ok')\n")  # long enough that a busy machine shows no gain by chance
        self.perf("make app.py faster")
        self.bash("python3 app.py", "took_s: 9.0")
        self.edit("app.py", FAST, why=self.REASON)
        self.edit("app.py", FAST)
        self.bash("python3 app.py", "took_s: 1.5")
        r = self.perfctl("finish", "sum", "--run", "python3 other.py")
        self.assertIn("as you asked", r.stdout, r.stderr)
        self.assertIn("Your version stays in the project", r.stdout)
        self.assertIn("6 times", r.stdout)
        self.assertEqual((self.p / "app.py").read_text(), FAST)

    def test_a_comment_does_not_hide_the_command_that_measures(self):
        for typed, plain in {"# Baseline: it's slow\npython3 app.py": "python3 app.py", "python3 app.py  # once more": "python3 app.py", "echo 'a # b' \"c # d\"": "echo 'a # b' \"c # d\"",
                             "cat > a.py <<'E'\n# kept 'x\nE\n# gone\npython3 a.py#1": "cat > a.py <<'E'\n# kept 'x\nE\n\npython3 a.py#1", "x ${#a} \\# b": "x ${#a} \\# b", "a <<E #c\n#k\nE": "a <<E \n#k\nE"}.items():
            self.assertEqual(trace.without_comments(typed), plain)
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("# Baseline: it's slow\npython3 app.py")
        self.assertEqual(trace.rows(trace.folder(self.m))[0]["key"], "python3 app.py")

    def test_the_question_says_that_nothing_ran_and_where_the_original_is(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        r = self.bash("cp app.py old.py; sed -i s/3000000/3/ app.py")
        self.assertIn("Nothing in this command ran", r.stderr)
        to = self.p.parent / "first"
        self.assertEqual(self.perfctl("reproduce", "--to", str(to)).returncode, 0)
        self.assertEqual((to / "versions/original/app.py").read_text(), SLOW)

    def test_a_plan_before_the_first_change_is_the_reason_for_the_later_ones_it_names(self):
        for f in ("load.py", "score.py"):
            (self.p / f).write_text(SLOW)
        self.perf("make it faster")
        self.edit("load.py", FAST, why="load.py takes 60% of the time and score.py 30%, so load.py goes first because it is the largest, then score.py.")
        self.edit("load.py", FAST)
        self.bash("python3 load.py")
        self.edit("bench.py", "print(1)")
        self.bash("python3 bench.py")
        (self.p / "score.py").write_text(FAST)
        trace.note_mine(self.m, [self.p / "score.py"])
        self.bash("python3 score.py")
        d = trace.folder(self.m)
        got = proof.changes(d, trace.rows(d))
        self.assertEqual([(x["files"], bool(x["text"]), x["new"]) for x in got], [(["load.py"], True, False), (["bench.py"], False, True), (["score.py"], True, False)])
        self.assertEqual({x["step"]: x["state"] for x in steps.evaluate(self.m)["steps"]}["choice"], "done")

    def test_two_measurements_that_disagree_are_not_done(self):
        d = self.p / "t"
        d.mkdir()
        (d / "v000.json").write_text('{"files": {}, "changed": {}}')
        (d / "v001.json").write_text('{"files": {}, "changed": {"a.py": "modified"}}')
        (d / "log.jsonl").write_text("".join(json.dumps({"cmd": "./x", "key": "./x", "version": v, "changes": 0, "ms": ms}) + "\n" for v, ms in ((0, 6600), (1, 1000))))
        self.assertIn("6.6 times", trace.disagrees(self.m, d, 1.27, "./x"))
        self.assertIsNone(trace.disagrees(self.m, d, 6.0, "./x"))

    def test_a_start_much_better_than_the_first_run_is_doubted(self):
        d = self.p / "t"
        d.mkdir()
        (d / "log.jsonl").write_text(json.dumps({"cmd": "./x", "key": "./x", "version": 0, "changes": 0, "ms": 6600}) + "\n")
        self.assertIn("6.6 s when the agent first ran it", trace.off_start(d, "./x", 1.3))
        self.assertIsNone(trace.off_start(d, "./x", 5.0))

    def test_a_function_with_a_time_is_a_part_and_not_the_goal(self):
        (self.p / "app.py").write_text("def score_all(x):\n    return x\n\n\ndef throughput(x):\n    return x\n")
        self.perf("make app.py faster")
        d = trace.folder(self.m)
        self.bash("python3 mine.py", "score_all: 1.9 s")
        self.assertNotEqual((self.m.raw().get("slo") or {}).get("outcome_metric"), "score_all")
        self.assertTrue(trace._a_function(d, "score_all_s", "make it faster"))
        self.assertFalse(trace._a_function(d, "score_all_s", "make score_all faster"))
        self.assertFalse(trace._a_function(d, "throughput", "make it faster"))

    def test_a_whole_job_from_a_subfolder_with_an_empty_perf_folder_has_one_record(self):
        w = self.p / "work"
        w.mkdir()
        (w / "app.py").write_text(SLOW)
        self.perf("make work/app.py faster")
        self.in_folder(w, "mkdir -p .perf/profiles")
        self.in_folder(w, "python3 app.py")
        r = subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "profile", "--", "python3", "app.py"], cwd=w, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.in_folder(w, f"python3 {ROOT}/scripts/perfctl.py profile -- python3 app.py > .perf/profiles/p.txt; true", "")
        (w / ".perf/profiles/p.txt").write_text(PROFILES["callgrind"][0])
        self.in_folder(w, "head -40 .perf/profiles/p.txt")
        d = trace.folder(self.m)
        self.assertEqual(trace.rows(d)[-1]["parts"][0]["name"], "score_all (app.c)")
        self.edit("work/app.py", FAST, why="The loop in score_all takes most of the time because it adds in Python, so it goes first.")
        self.edit("work/app.py", FAST)
        self.in_folder(w, "python3 app.py")
        out = self.stop("done", again=True)
        self.assertRegex(out.stdout + out.stderr, r"(?s)times better, the same answer|times better.*(?:answer|compared output) is the same")
        for c in ("python3 -c \"open('result.json','w').write('{}')\"", "ls"):
            self.in_folder(w, c)
            self.stop("The result is in result.json.")
        self.assertEqual([x.name for x in (self.p / ".perf/trace").iterdir()], ["001"])
        self.assertEqual([x.name for x in (w / ".perf").iterdir()], ["profiles"])
        self.assertIn("times better", self.report())

    def test_a_command_in_a_folder_beside_the_project_belongs_to_the_open_record(self):
        other = self.p.parent / "elsewhere"
        other.mkdir()
        self.perf("p95 must be under 200 ms")
        self.in_folder(other, "./ctl bench --json", p95(400))
        self.assertEqual(self.m.raw()["slo"]["outcome_metric"], "p95_ms")
        self.assertEqual(list(other.iterdir()), [])

    def test_only_a_profile_that_the_job_wrote_is_read_as_one(self):
        (self.p / "old.txt").write_text(PROFILES["gprof"][0])
        self.perf("make it faster")
        (self.p / "new.txt").write_text(PROFILES["gprof"][0])
        self.edit("mine.txt", PROFILES["gprof"][0])
        for f, n in (("old.txt", 0), ("mine.txt", 0), ("new.txt", 1)):
            self.bash(f"cat {f}")
            self.assertEqual(len(trace.rows(trace.folder(self.m))), n, f)

    def test_versions_paths_and_flags_are_neither_goal_nor_target(self):
        for text, target in (("make it faster; all of it is under /home/u/run3/app", None), ("it must run on at least python 3.9, and p95 under 200 ms", "under 200 ms"), ("throughput above 300 tokens/s", "above 300 tokens/s")):
            self.assertEqual(nudge.wanted(text), target)
        self.perf("make the build faster")
        self.bash("./tool bench", '{"python_version": 3.12, "match": 1}')
        self.assertIsNone(self.m.raw()["slo"].get("outcome_metric"))
        self.bash("./tool bench", '{"python_version": 3.12, "match": 1, "build_s": 4.5}')
        self.assertEqual(self.m.raw()["slo"]["outcome_metric"], "build_s")

    def test_numbers_that_were_printed_close_the_record_when_no_comparison_is_possible(self):
        (self.p / "app.rs").write_text("slow")
        self.perf("make app.rs faster")
        self.bash("./app", "42")
        self.edit("app.rs", "fast", why="The loop takes most of the time because it adds one by one, so it goes first.")
        self.edit("app.rs", "fast")
        self.bash("./app --bench", "seconds: 1")
        self.assertIn("perfctl.py finish", self.stop("done" + LAST).stderr)
        self.setUp()
        (self.p / "app.rs").write_text("slow")
        self.perf("make app.rs faster")
        for s in (2.0, 0.5):
            if s < 1:
                self.edit("app.rs", "fast", why="The loop takes most of the time because it adds one by one, so it goes first.")
                self.edit("app.rs", "fast")
            for x in (s, s * 1.01, s * 0.99):
                self.bash("./app --bench", f"run_seconds: {x}")
        out = self.stop("done", again=True)
        self.assertNotIn("perfctl.py finish", out.stderr)
        self.assertEqual(self.m.status(), "stopped")
        report = (self.p / ".perf/reports/report.md").read_text()
        self.assertIn("The versions were not run in turn", report)
        self.assertIn("own runs of './app --bench'", report)


class InRecordTest(ProofBase):
    """While /perf keeps the record no command leads to a second mission or to its gates."""
    PC = f"python3 {ROOT}/scripts/perfctl.py"

    def pc(self, *argv, cwd=None):
        return subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), *argv], cwd=cwd or self.p, env=dict(self.env, CLAUDE_CODE_SESSION_ID="s"), capture_output=True, text=True)

    def test_default_memory_respects_the_job_budget_but_explicit_requests_still_fail(self):
        from aiperf import hwprobe, preflight
        from helpers import write_as_perfctl
        self.perf("make app.py faster")
        write_as_perfctl(preflight.inventory_path(self.m), {
            "host": {"boot_id": hwprobe.boot_id(), "cgroup_limits": {"memory_max_gb": 4}},
            "display": {"graphical_session": False}, "memory": {"available_gb": 16}, "accelerator": {"status": "none"}})
        cmd = ("--", "python3", "-c", "print(42)")
        r = self.pc("time", *cmd)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("42", r.stdout)
        r = self.pc("time", "--memory-gb", "8", *cmd)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("only 2.0 GB can be used safely", r.stderr)

    def test_the_question_before_the_first_change_leads_to_a_profile_and_on(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        r = self.edit("app.py", FAST, why="The loop takes most of the time because it adds in Python, so it goes first.")
        self.assertIn("perfctl.py profile -- <command>", r.stderr)
        self.assertNotIn("`baseline:`", r.stderr)
        done = self.pc("profile", "--", "python3", "app.py")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.bash(f"{self.PC} profile -- python3 app.py", done.stdout).returncode, 0)
        d = trace.folder(self.m)
        self.assertEqual((trace.rows(d)[-1]["key"], "ms" in trace.rows(d)[-1]), ("python3 app.py", False))
        self.assertIn("app.py", trace.rows(d)[-1]["parts"][0]["name"])
        self.assertEqual(self.edit("app.py", FAST).returncode, 0)
        self.assertNotIn("split", steps.lacking(self.m, steps.FIRST))
        out = self.pc("measure", "--", "python3", "app.py").stdout
        self.bash(f"{self.PC} measure -- python3 app.py", out)
        self.assertIn("5 readings", trace.rows(d)[-1]["spread"])
        self.assertIsNotNone(trace.folder(self.m))

    def test_a_command_that_only_waits_for_another_process_is_no_split(self):
        (self.p / "app.py").write_text("import time\ntime.sleep(1)\n")
        (self.p / "bench.py").write_text("import subprocess, sys\nsubprocess.run([sys.executable, 'app.py'])\nprint('median_s: 1.0')\n")
        self.perf("make app.py faster")
        r = self.pc("profile", "--", "python3", "bench.py")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("Give the command that it starts", r.stderr)

    def test_no_command_opens_a_second_record_from_another_folder(self):
        self.perf("make app.py faster")
        other = self.p.parent / "elsewhere"
        other.mkdir()
        for argv in (["init", "--title", "x"], ["start", "faster", "--run", "python3 app.py", "--output", "-"], ["capture", "--recipe", "x"], ["contract", "next"], ["use", "best"], ["check", "x"], ["close"], ["mode", "full"]):
            r = self.pc(*argv, cwd=other)
            self.assertEqual(r.returncode, 1, argv)
            self.assertIn("not needed here", r.stderr, argv)
            self.assertNotRegex(r.stderr, r"perfctl(?:\.py)? (?:init|start|confirm-slo|measure first|next)\b(?!:)", argv)
        self.assertEqual((list(other.iterdir()), self.m.tracing()), ([], True))
        (self.p / "app.py").write_text("print(sum(range(9)))\n")
        self.assertEqual(self.pc("profile", "--", "python3", str(self.p / "app.py"), cwd=other).returncode, 0)
        self.assertEqual(list(other.iterdir()), [])

    def test_the_team_commands_of_the_user_replace_the_record(self):
        for typed in ("/perf-mission make app.py faster", "/aiperf:perf-team make app.py faster"):
            self.perf("make app.py faster")
            self.assertEqual(self.pc("init", "--title", "x").returncode, 1)
            self.hook("prompt_submit", prompt=typed)
            r = self.pc("init", "--title", "x")
            self.assertEqual(r.returncode, 0, r.stderr)
            shutil.rmtree(self.p / ".perf")

    def test_help_is_never_refused_and_never_decides(self):
        self.perf("make app.py faster")
        for c in (f"for c in use approve; do {self.PC} $c -h; done", f"{self.PC} approve -h", f"{self.PC} $c --help"):
            self.assertEqual(self.bash(c, "usage").returncode, 0, c)
        for c in (f"{self.PC} $c", f"{self.PC} approve 1 kubectl", f'c=approve; bash -c "{self.PC} $c" -h', f"{self.PC} $c > -h", f"{self.PC} $c # -h", f"{self.PC} $c \\\n -h; {self.PC} $c", f"{self.PC} approve --iteration 1 -- kubectl $(x) -h; {self.PC} pause"):
            self.assertEqual(self.bash(c, "").returncode, 2, c)
        r = self.pc("approve", "--iteration", "1", "--", "kubectl", "-h")
        self.assertEqual((r.returncode, r.stdout[:6]), (0, "usage:"))


class ValuesTest(ProofBase):
    def test_a_before_or_after_that_nothing_printed_is_sent_back_once(self):
        for text, back in (("p95 went from 1,671 ms to 500 ms.", True), ("p95: 1.671 s -> 1.2 s", False), ("p95 went from 1,671 ms to 1,200 ms; queue wait from 90 ms to 10 ms.", False),
                           ("| p95 | 1671 ms | 480 ms |", True), ("| p95 | 1,671 ms | 1,200 ms |", False), ("I raised the limit from 8 to 64 and p95 is lower.", False), ("p95 fell from 1671 ms to about 1200 ms, still above the 800 ms target.", False)):
            self.setUp()
            self.perf("p95 must be under 800 ms")
            self.bash("./ctl bench", p95(1671))
            self.bash("./ctl set a 1", "ok", why="The queue is the largest wait of all the parts, so it goes first.\n" + FIRST)
            self.bash("./ctl bench", p95(1200))
            r = self.stop(text + LAST)
            self.assertEqual(r.returncode == 2, back, (text, r.stderr))
            if back:
                self.assertRegex(r.stderr, "no command printed|times better, and the numbers")
                self.assertIn("which no command printed", self.stop(text + LAST, again=True).stdout)

    def test_what_is_served_is_no_other_number(self):
        self.perf("p95 must be under 100 ms")
        self.bash("./ctl bench", p95(400, requests_per_s=9))
        self.bash("./ctl set a 1", "ok", why="The queue is the largest wait of all the parts, so it goes first.\n" + FIRST)
        self.bash("./ctl bench", p95(300, requests_per_s=9))
        self.assertEqual(self.stop("Requests are served 5x faster." + LAST).returncode, 2)


class StoredSessionsTest(ProofBase):
    """What the count over stored sessions found missing or wrong in their reports."""

    def test_a_question_to_an_admin_program_is_no_change(self):
        for c in ("kubectl rollout status deploy/x", "systemctl status x", "ssh h systemctl status x", "ip -s link", "tc qdisc show dev eth0", "sysctl -n vm.swappiness", "helm get values x", "mount | grep nfs", "sudo ip route",
                  "cpupower frequency-info", "kill -0 12", "./ctl get set", "./ctl change-log", "./ctl start-time"):
            self.assertFalse(trace.changes_system(c), c)
        for c in ("kubectl rollout restart deploy/x", "systemctl restart x", "sysctl -w vm.swappiness=1", "sysctl vm.swappiness=1", "ip link set eth0 up", "tc qdisc add dev eth0 root netem", "helm upgrade x y", "./ctl limits set 4",
                  "./ctl set-limit 4", "docker exec x sysctl vm.max=3", "ssh h 'systemctl status x; systemctl restart x'", "kill 12", "mount /dev/x /y", "iptables -A INPUT", "git status; ./ctl restart web"):
            self.assertTrue(trace.changes_system(c), c)

    def test_a_measurement_beside_perfctl_or_inside_its_guard_is_kept(self):
        self.perf("p95 must be under 200 ms")
        pc = f"python3 {ROOT}/scripts/perfctl.py"
        self.bash(f"./ctl bench --json; {pc} scenario queueing", p95(400))
        self.bash(f"{pc} guard --memory-gb 2 --device cpu -- ./ctl bench --json", p95(410))
        self.bash(f"{pc} scenario queueing", "p95 99 ms")
        got = [(r["key"], r["values"]["p95_ms"]["value"]) for r in trace.rows(trace.folder(self.m))]
        self.assertEqual(got, [("./ctl bench --json", 400), ("./ctl bench --json", 410)])

    def test_the_report_names_what_measured_the_start_what_varies_and_what_was_refused(self):
        self.perf("p95 must be under 200 ms")
        long = "./ctl bench " + " ".join(f"--option-number-{i} {i}" for i in range(20)) + " --name the-measurement"
        for v in (400, 408):
            self.bash(long, p95(v))
        self.assertEqual(self.bash("kubectl delete pod x", "").returncode, 2)
        self.says({"type": "tool_use", "id": "g", "name": "Bash", "input": {"command": "python3 x/perfctl.py scenario kv-cache-pressure"}})
        self.bash("./ctl set batch 8", "ok", why=ReasonTest.WHY + "\n" + FIRST)
        self.bash(long, p95(150))
        words = "p95 is 150 ms. " + "More about what was done here. " * 60 + "The tokenizer is left."
        self.stop(words + LAST)
        t = self.report()
        self.assertRegex(t, r"The start was measured with `\./ctl bench .*--name the-measurement`, 2 times")
        self.assertIn("2 readings from 400 to 408", t)
        self.assertIn("**Did the results stay the same**: by what was printed", t)
        self.assertIn("The tokenizer is left.", t)
        self.assertIn("scenario kv-cache-pressure", t)
        self.assertRegex(t, r"Refused before they ran:\n\n- `.*kubectl delete pod x")
        self.assertNotIn("aiperf: before this change", t)

    def test_another_session_goes_on_with_the_open_record_and_a_limit_stops_it(self):
        self.perf("p95 must be under 100 ms")
        self.bash("./ctl bench --json", p95(400, queue_wait_ms=300, decode_ms=60))
        told = self.perfctl("limit", "--minutes", "30", "--changes", "1")
        self.assertEqual(json.loads(told.stdout)["limits"]["max_iterations"], 1)
        self.assertNotEqual(self.perfctl("limit").returncode, 0)
        self.hook("prompt_submit", session_id="t", prompt="/aiperf:perf continue")
        call = {"session_id": "t", "tool_name": "Bash", "tool_input": {"command": "./ctl bench --json"}, "tool_use_id": "x"}
        self.hook("pre_bash", **call)
        self.hook("post_bash", tool_response={"stdout": p95(390)}, **call)
        self.assertEqual((len(trace.rows(trace.folder(self.m))), self.m.raw()["goal_in_the_users_words"]), (2, "p95 must be under 100 ms"))
        self.assertEqual(json.loads(self.perfctl("--json", "status").stdout)["next"]["action"], "choice")
        self.perf("something else: throughput must be over 5")  # any other words are a new job
        self.assertEqual(trace.rows(trace.folder(self.m)), [])

    def program(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make python3 app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", FAST, why="The loop takes most of the time because it adds in Python, so it goes first.\n" + FIRST)
        self.bash("python3 app.py")
        r = self.stop("Faster." + LAST)
        if r.returncode == 2 and "Doubt, tell the user: its first run took" in r.stderr:
            r = self.stop("The first run was slower. app.py sums the whole range from scratch every time." + LAST, again=True)
        self.assertIn("AIPERF record", r.stdout, r.stderr)
        self.assertEqual([v for v, _ in self.verdicts()], ["accept"])

    def test_the_answer_after_the_comparison_is_in_the_record_too(self):
        self.program()
        self.stop("The final word: nothing else is worth it." + LAST, again=True)
        self.assertIn("The final word", self.report())
        self.assertEqual(self.perfctl("verify").returncode, 0)

    def test_a_copy_of_the_project_can_go_back_and_another_project_is_left_alone(self):
        import shutil
        self.program()
        t = self.report()
        self.assertIn("**What is left**, in the agent's words", t)
        self.assertNotIn("a change to the whole program", t)
        for name, text, works in (("copy", None, True), ("other", "print('somebody else')\n", False)):
            to = self.p.parent / name
            shutil.copytree(self.p, to)
            if text:
                (to / "app.py").write_text(text)
            subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "use", "original"], cwd=to, env=self.env, capture_output=True, text=True)
            self.assertEqual((to / "app.py").read_text(), SLOW if works else text)


class FalseEntriesTest(ProofBase):
    """Three entries that code itself got wrong in a job with one change that did not help."""

    def test_a_change_that_the_system_took_back_is_not_called_kept_and_the_whole_is_no_part(self):
        self.perf("p95 latency must be under 200 ms")
        self.bash("./ctl bench", "p95 latency: 400 ms")
        self.bash("./ctl apply cache", json.dumps({"p95_latency_ms_before": 400.0, "p95_latency_ms_after": 404.0, "status": "reverted, no gain"}), why=ReasonTest.WHY + "\n" + FIRST)
        self.stop("done" + LAST)
        t = self.report()
        now = {x["step"]: x for x in read_json(self.m.root / "steps.json")["steps"]}
        self.assertEqual(self.verdicts()[0][0], "reject")
        self.assertNotIn("every change was kept", t)
        self.assertEqual(now["keep"]["evidence"]["how"], "the system took change 1 back itself")
        self.assertNotIn("### Measured before change 1", t)
        self.assertIn("**no sizes of parts** in what was printed before the first change", t)
        self.assertNotEqual(now["split"]["state"], "done")
        self.assertIn("The start was measured with `./ctl bench`, once.", t)
        self.assertEqual(now["baseline"]["evidence"]["measured_with"], "./ctl bench")

    def test_one_undo_does_not_answer_for_two_changes(self):
        v = lambda n, verdict, change, **k: dict(iteration=n, verdict=verdict, change=change, **k)  # noqa: E731
        got = steps._still_there([v(1, "reject", "./ctl set a 1"), v(2, "reject", "./ctl set b 1"), v(3, "reject", "./ctl revert b"), v(4, "accept", "./ctl set c 1")])
        self.assertEqual(([x["iteration"] for x in got[0]], got[1], got[2]), ([1], [], ["2"]))
        self.assertEqual(steps._still_there([v(1, "reject", "a"), v(2, "void", "b"), v(3, "reject", "./ctl reset")])[0], [])


class TroubleTest(ProofBase):
    def test_a_look_at_the_files_that_fails_costs_no_command_and_is_named(self):
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        d = trace.folder(self.m)
        objects = d / "objects"
        objects.rename(d / "gone")
        objects.write_text("not a folder")  # the copy of a new file fails
        (self.p / "new.py").write_text("print(1)")
        self.bash("./ctl bench --json", p95(410))
        self.assertEqual([r["values"]["p95_ms"]["value"] for r in trace.rows(d)], [400, 410])
        self.stop("done" + LAST)
        now = {x["step"]: x["state"] for x in read_json(self.m.root / "steps.json")["steps"]}
        self.assertEqual(now["record"], "missing")
        self.assertIn("Not written down whole", self.report())


class GpuProfileTest(ProofBase):
    """A program that uses the GPU gets one real profile before its first change; nothing else is held up by it."""
    TRAIN = "import model\nmodel.run()\n"
    MODEL = "import time\nDEVICE = 'cuda'\n\n\ndef run():\n    time.sleep(0.05)\n    print('step_ms: 50')\n"
    WHY = "The batch loading goes first because the GPU waits for it most of the time."

    def setUp(self):
        super().setUp()
        self.bin = self.p.parent / "bin"
        self.bin.mkdir()
        (self.bin / "nvidia-smi").write_text(f"#!{sys.executable}\nimport sys\nV = {{'index': 0, 'name': 'A GPU', 'memory.total': 8000, 'memory.used': 100, 'memory.free': 7900, 'temperature.gpu': 40, 'display_active': 'Disabled'}}\n"
                                             "q = next((a.split('=')[1] for a in sys.argv if a.startswith('--query-gpu=')), None)\nprint(', '.join(str(V.get(k, 'N/A')) for k in q.split(',')) if q else '')\n")
        (self.bin / "nvidia-smi").chmod(0o755)
        self.env = dict(self.env, PATH=f"{self.bin}:{self.env.get('PATH') or os.environ['PATH']}", AIPERF_TOOLS_DIR=str(self.p.parent / "none"))
        (self.p / "train.py").write_text(self.TRAIN)
        (self.p / "model.py").write_text(self.MODEL)

    def tool(self, name, text):
        (self.bin / name).write_text(f"#!/bin/bash\n{text}\n")
        (self.bin / name).chmod(0o755)

    def nsys(self, sql):
        """A stand-in: `profile` runs the program and writes a report, `export` writes the tables."""
        (self.bin / "tables.sql").write_text(sql)
        self.tool("nsys", 'if [ "$1" = profile ]; then\n  while [ "$1" != -o ]; do shift; done\n  echo rep > "$2.nsys-rep"; shift 2; "$@"; exit 143\nfi\n'
                          f"python3 -c \"import sqlite3,sys; d=sqlite3.connect(sys.argv[1]); d.executescript(open('{self.bin}/tables.sql').read()); d.commit()\" \"$5\"")

    KERNELS = ("create table StringIds(id, value); insert into StringIds values (1, 'conv2d'), (2, 'cudaMemcpy'); create table CUPTI_ACTIVITY_KIND_KERNEL(deviceId, start, end, shortName);"
               "insert into CUPTI_ACTIVITY_KIND_KERNEL values (0, 700000000, 1000000000, 1); create table CUPTI_ACTIVITY_KIND_RUNTIME(nameId, start, end); insert into CUPTI_ACTIVITY_KIND_RUNTIME values (2, 0, 600000000);")

    def test_the_first_change_waits_for_a_profile_that_one_command_takes(self):
        self.nsys(self.KERNELS)
        self.perf("make train.py faster")
        self.bash("python3 train.py")
        r = self.edit("model.py", self.MODEL.replace("0.05", "0.01"), why=self.WHY)
        self.assertEqual(r.returncode, 2)
        go = re.search(r"`(python3 \S+ profile --device gpu -- python3 train.py)`", r.stderr)
        self.assertTrue(go, r.stderr)
        self.assertNotIn("0.01", (self.p / "model.py").read_text())
        out = self.bash(go.group(1))
        got = subprocess.run(["bash", "-c", go.group(1)], cwd=self.p, env=self.env, capture_output=True, text=True)
        self.assertIn("gpu_working_share_pct=30.0", got.stdout, got.stderr)
        self.assertIn("conv2d: 0.3 s", got.stdout)
        self.assertIn("by Nsight Systems", got.stdout)
        r = self.edit("model.py", self.MODEL.replace("0.05", "0.01"))
        self.assertNotIn("uses the GPU, and no profile", r.stderr)

    def test_a_try_that_fails_lets_the_change_through_and_stands_in_the_record(self):
        self.perf("make train.py faster")
        self.bash("python3 train.py")
        self.assertIn("uses the GPU", self.edit("model.py", self.MODEL + "\n", why=self.WHY).stderr)
        r = subprocess.run([sys.executable, f"{ROOT}/scripts/perfctl.py", "profile", "--device", "gpu", "--", "python3", "train.py"], cwd=self.p, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no profile of the GPU could be taken: the PyTorch profiler wrote no trace", r.stderr)
        self.assertNotIn("uses the GPU, and no profile", self.edit("model.py", self.MODEL + "\n").stderr)
        step = next(x for x in steps.evaluate(self.m)["steps"] if x["step"] == "goodput")
        self.assertEqual(step["state"], "not_measured")
        self.assertIn("PyTorch profiler", step["reason"])

    def test_the_pytorch_profiler_takes_the_sample_without_nsight_systems(self):
        (self.p / "torch").mkdir()  # a stand-in: it writes one kernel when it is told to end
        (self.p / "torch/__init__.py").write_text("from . import cuda\n")
        (self.p / "torch/cuda.py").write_text("on = [False]\nis_available = lambda: True\nis_initialized = lambda: on[0]\nsynchronize = lambda: None\n")
        (self.p / "torch/profiler.py").write_text("import json, time\n\n\nclass ProfilerActivity:\n    CPU, CUDA = 0, 1\n\n\nclass profile:\n    def __init__(self, activities):\n        pass\n\n    def __enter__(self):\n        self.t = time.time()\n\n"
                                                  "    def __exit__(self, *a):\n        self.t = time.time() - self.t\n\n    def export_chrome_trace(self, out):\n        us = self.t * 1e6\n"
                                                  "        json.dump({'traceEvents': [{'ph': 'X', 'cat': 'cpu_op', 'name': 'load', 'ts': 0, 'dur': us}, {'ph': 'X', 'cat': 'kernel', 'name': 'relu', 'ts': 0, 'dur': us / 4, 'args': {'device': 0}}]}, open(out, 'w'))\n")
        (self.p / "train.py").write_text("import sys, time, torch\nif __name__ == '__main__':\n    torch.cuda.on[0] = True\n    for _ in range(int(sys.argv[1])):\n        time.sleep(0.05)\n")
        env = dict(self.env, PYTHONPATH=os.pathsep.join([str(self.p), self.env["PYTHONPATH"]]))
        for steps_, most in (("10", "20"), ("400", "1")):  # one that ends by itself, and one that is stopped
            out, t = self.p / "t.json", time.time()
            r = subprocess.run([sys.executable, f"{ROOT}/scripts/aiperf/torchtrace.py", str(out), most, "train.py", steps_], cwd=self.p, env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertLess(time.time() - t, 10)
            self.assertEqual(goodput.read(out)["gpu_working_share_pct"], 25.0)
            out.unlink()
        self.perf("make train.py faster")
        self.bash("python3 train.py 10", "done")
        self.env["PYTHONPATH"] = env["PYTHONPATH"]
        r = subprocess.run([sys.executable, f"{ROOT}/scripts/perfctl.py", "profile", "--device", "gpu", "--", "python3", "train.py", "10"], cwd=self.p, env=self.env, capture_output=True, text=True)
        self.assertIn("by PyTorch profiler", r.stdout, r.stderr)
        self.bash("python3 perfctl.py profile --device gpu -- python3 train.py 10", r.stdout)
        now = {x["step"]: x for x in steps.evaluate(self.m)["steps"]}
        self.assertEqual((now["goodput"]["state"], now["split"]["state"]), ("done", "done"), now["split"])

    def test_a_missing_right_is_quoted_and_not_tried_again(self):
        from aiperf import gpuprofile
        ran = []

        def run(argv, seconds):
            ran.append(argv[:2])
            (self.p / "x.nsys-rep").write_text("rep")
            (self.p / "x.sqlite").write_bytes(b"{}")
            return 0, "Processing events...\nCUPTI_ERROR_INSUFFICIENT_PRIVILEGES: ask your administrator\n"
        self.nsys("")
        with mock.patch.dict(os.environ, {"PATH": self.env["PATH"]}):
            doc, why = gpuprofile.take(["./a.out"], self.p / "x", run)
        self.assertIsNone(doc)
        self.assertIn("CUPTI_ERROR_INSUFFICIENT_PRIVILEGES: ask your administrator", why)
        self.assertEqual(len(ran), 2)  # one sample and one export

    def test_it_is_asked_three_times_at_most(self):
        self.perf("make train.py faster")
        self.bash("python3 train.py")
        said = ["uses the GPU, and no profile" in self.edit("model.py", self.MODEL + "\n", why=self.WHY).stderr for _ in range(5)]
        self.assertEqual(said, [True, True, True, False, False])

    def test_other_work_is_not_held_up(self):
        (self.p / "plain.py").write_text(SLOW)
        self.perf("make plain.py faster")
        self.bash("python3 plain.py")
        self.assertNotIn("uses the GPU", self.edit("plain.py", FAST, why=self.WHY).stderr)  # a CPU program on a machine with a GPU
        self.setUp()
        (self.bin / "nvidia-smi").unlink()
        self.perf("make train.py faster")
        self.bash("python3 train.py")
        self.assertNotIn("uses the GPU", self.edit("model.py", self.MODEL + "\n", why=self.WHY).stderr)  # no GPU here
        self.setUp()
        self.perf("p95 latency must be under 200 ms")
        self.bash("./ctl bench --device cuda --json", p95(400))
        self.assertNotIn("uses the GPU", self.bash("./ctl set pool 8", "ok", why=self.WHY).stderr)  # a system reached through commands
        self.setUp()
        (self.p / "prof.py").write_text("import torch.profiler\nimport model\n")
        self.perf("make train.py faster")
        self.bash("python3 train.py")
        self.bash("python3 prof.py", "conv2d 30 ms")
        self.assertNotIn("uses the GPU", self.edit("model.py", self.MODEL + "\n", why=self.WHY).stderr)  # Claude took one itself


class GoodputTest(ProofBase):
    def trace_file(self, name, busy):
        x = lambda cat, n, a, b, **k: {"ph": "X", "cat": cat, "name": n, "ts": a, "dur": b - a, "args": k}  # noqa: E731
        (self.p / name).write_text(json.dumps({"traceEvents": [x("user_annotation", "ProfilerStep#1", 0, 1000), x("cpu_op", "load_batch", 0, 1000 - busy), x("kernel", "conv", 1000 - busy, 1000, device=0), x("kernel", "relu", 1000 - busy, 990, device=0)]}))

    def test_the_share_in_which_the_gpu_works_and_what_runs_while_it_waits(self):
        self.trace_file("t.json", 300)
        doc = json.loads(self.perfctl("--json", "goodput", "t.json").stdout)
        self.assertEqual((doc["gpu_working_share_pct"], doc["gpu_idle_share_pct"], doc["host_while_the_gpu_waits"]), (30.0, 70.0, [{"name": "load_batch", "share_pct": 70.0}]))
        import sqlite3
        db = sqlite3.connect(self.p / "n.sqlite")
        db.executescript("create table StringIds(id, value); insert into StringIds values (1, 'read'); create table CUPTI_ACTIVITY_KIND_KERNEL(deviceId, start, end); insert into CUPTI_ACTIVITY_KIND_KERNEL values (0, 0, 400), (0, 200, 500);"
                         "create table CUPTI_ACTIVITY_KIND_MEMCPY(deviceId, start, end); insert into CUPTI_ACTIVITY_KIND_MEMCPY values (0, 450, 600); create table OSRT_API(nameId, start, end); insert into OSRT_API values (1, 600, 1000);")
        db.commit()
        db.close()
        doc = json.loads(self.perfctl("--json", "goodput", "n.sqlite").stdout)
        self.assertEqual((doc["gpu_working_share_pct"], doc["gpu_copy_share_pct"], doc["gpu_idle_share_pct"], doc["host_while_the_gpu_waits"][0]["name"]), (50.0, 10.0, 40.0, "read"))

    def test_no_gpu_work_in_the_file_is_not_measured(self):
        (self.p / "t.json").write_text('{"traceEvents": []}')
        for f in ("t.json", "none.json", "x.nsys-rep"):
            r = self.perfctl("goodput", f)
            self.assertIn("could not be measured", r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_the_record_has_it_at_the_start_and_the_end_and_not_from_samples(self):
        self.perf("step time must be under 50 ms")
        self.bash("nvidia-smi --query-gpu=utilization.gpu --format=csv", "gpu_busy_pct=99")
        pc = f"python3 {ROOT}/scripts/perfctl.py goodput t.json"
        for busy in (300, 800):
            self.trace_file("t.json", busy)
            self.bash(pc)
        got = proof._goodput(trace.rows(trace.folder(self.m)))
        self.assertIn("gpu_working_share_pct 30% at the first reading, 80% at the last", got)
        self.assertIn("gpu_idle_share_pct 70%", got)
        self.assertIn("no proof that nothing can be gained", got)
        self.assertNotIn("99", got)


class BookTest(ProofBase):
    def test_the_split_brings_up_a_guide_once_and_the_record_says_whether_it_was_used(self):
        self.perf("p95 must be under 100 ms")
        r = self.bash("./ctl bench --json", p95(400, data_wait_ms=300, decode_ms=60))
        self.assertIn("gpu-waits-for-data", r.stdout)
        self.assertEqual(self.bash("./ctl bench --json", p95(400, data_wait_ms=300, decode_ms=60)).stdout, "")
        self.says({"type": "tool_use", "id": "g", "name": "Bash", "input": {"command": "python3 x/perfctl.py scenario gpu-waits-for-data"}})
        for n in (1, 2):
            self.bash(f"./ctl set workers {n}", "ok", why=ReasonTest.WHY + "\n" + FIRST)
            r = self.bash("./ctl bench --json", p95(400 + n, data_wait_ms=300, decode_ms=60))
        self.assertIn("aiperf:specialist", r.stdout)
        self.stop("done" + LAST)
        self.assertRegex(self.report(), r"for the largest part, data_wait_ms: gpu-waits-for-data.*Used: gpu-waits-for-data\.")
        self.assertRegex(self.report(), r"after two changes without a gain: .*Used: none of them")


class ReviewTest(ProofBase):
    """What an independent review of the record found: a number counts only when the same command, in the same folder, finished and printed the same named metric."""
    B, WHY = "./ctl bench --json", "This goes first because it looked like the main delay."

    def job(self, goal, *cmds, says="done"):
        self.perf(goal)
        for cmd, out, *broken in cmds:
            if re.search(r" (?:set|apply|revert|reset-\w+) ", cmd + " "):
                self.bash(cmd, out, why=self.WHY)  # the first one may be asked for the missing steps
            if broken:
                self.n += 1
                call = {"tool_name": "Bash", "tool_input": {"command": cmd}, "tool_use_id": str(self.n)}
                self.hook("pre_bash", **call)
                self.hook("post_bash", hook_event_name="PostToolUseFailure", error=out, **call)
            elif not re.search(r" (?:set|apply|revert|reset-\w+) ", cmd + " ") or not [r for r in trace.rows(trace.folder(self.m)) if r["cmd"] == cmd]:
                self.bash(cmd, out)
        self.stop(says + LAST, again=True)
        return [(v["verdict"], (v.get("outcome") or {}).get("metric"), ((v.get("outcome") or {}).get("after") or {}).get("median")) for v in
                (json.loads(p.read_text()) for p in sorted((self.m.root / "verdicts").glob("[0-9]*.json")))]

    P95 = "p95 latency must be under 200 ms"

    def p95(self, n):
        return json.dumps({"p95_ms": n, "completed": 200})

    def test_a_run_that_crashed_measures_nothing(self):
        got = self.job(self.P95, (self.B, self.p95(400)), ("./ctl set pool 1", "ok"), (self.B, self.p95(12) + "\nError: worker crashed with exit code 1", 1), (self.B, self.p95(390)))
        self.assertEqual(got, [("reject", "p95_ms", 390)])

    def test_a_missed_goal_is_no_crash(self):
        for text in ("SLO missed", "Error: p95 is above the goal", "AssertionError: 400 > 200", "errors: 0\nError rate: 0.1"):
            self.assertFalse(trace._broke(text), text)
        for text in ("Traceback (most recent call last):\nValueError: x", "Segmentation fault (core dumped)", "Killed", "Error: connection refused", "Exit code 137"):
            self.assertTrue(trace._broke(text), text)

    def test_a_setting_is_no_measurement(self):
        got = self.job(self.P95, (self.B, self.p95(400)), ("./ctl set timeout 200ms", "Applied config. timeout 500 ms -> 200 ms"))
        self.assertEqual([x[0] for x in got], ["void"])
        self.assertEqual(self.m.raw()["slo"]["outcome_metric"], "p95_ms")
        self.assertTrue(fields.settings("./ctl set batch_wait 5", "batch wait"))
        self.assertFalse(fields.settings("./ctl tune --metric p95", "p95", self.P95))

    def test_a_change_gets_nothing_of_the_gain_before_it(self):
        got = self.job(self.P95, (self.B, self.p95(400)), ("./ctl apply a", "p95_ms 400 ms -> 200 ms"), ("./ctl apply b", "ok"), (self.B, self.p95(250)))
        self.assertEqual([x[0] for x in got], ["accept", "void"])

    def test_words_that_say_the_opposite(self):
        for text in ("reverted, no gain", "no gain, so rolled back", '{"status": "reverted"}', "change restored"):
            self.assertTrue(trace.says_undone(text), text)
        for text in ("not reverted, awaiting review", '{"reverted": false}', "could not be rolled back", "can be reverted with ./ctl revert", "never restored", "failed to roll back"):
            self.assertFalse(trace.says_undone(text), text)

    def test_another_folder_is_another_measurement(self):
        for x in ("full", "small"):
            (self.p / x).mkdir()
        got = self.job(self.P95, ("cd full && python3 bench.py", self.p95(800)), ("./ctl set a 1", "ok"), ("cd small && python3 bench.py", self.p95(80)))
        self.assertEqual([x[0] for x in got], ["void"])
        self.assertEqual(trace.place(self.m, "cd full && curl http://x/metrics", "."), "")
        self.assertEqual(trace.place(self.m, "cd full && ./bench", str(self.p / "full")), "full")
        self.assertEqual(trace.place(self.m, f"cd {self.p} && ./bench", "full"), "")

    def test_more_is_better_for_a_rate_and_unknown_names_are_not_judged(self):
        self.assertEqual(self.job("make storage iops faster", (self.B, '{"iops": 5000}'), ("./ctl set queue 1", "ok"), (self.B, '{"iops": 2000}')), [("reject", "iops", 2000)])

    def test_a_figure_is_backed_by_the_same_unit_only(self):
        d = self.p
        figures.typed(d, "./ctl set timeout 200ms")
        figures.printed(d, '{"p95_ms": 412, "completed": 150, "ratio": 0.42}', "bench")
        figures.printed(d, "part   time (ms)\nparse   88\np95 latency: 200 ms\ntimeout 200 ms", "table")
        got = figures.check(d, "p95 is 412 ms, 150 GB, 42% of it, parse 88 ms, 88 GB, and 200 ms")
        self.assertEqual(got["no_unit"], {"150 GB": "bench", "88 GB": "table"})
        self.assertIn("not seen with this unit: 150 GB (`bench`)", figures.note(got)[0])
        self.assertEqual(figures.check(d, "in all 9.7 GB")["not_measured"], ["9.7 GB"])
        figures.printed(d, "step breakdown over 50 steps (ms):\nrank  fwd+bwd  data_wait  total  (world size 1)\nr0    2688.4   4546.9     7591.1", "prof")
        figures.printed(d, "#       size    count   type   time(us)  algbw(GB/s)  busbw(GB/s)\n  1048576  524288   bf16     812.0       90.10       181.05", "nccl")
        self.assertEqual(figures.check(d, "181 GB/s in 812 us")["printed"], {"181 GB/s": "nccl", "812 us": "nccl"})
        self.assertEqual(figures.check(d, "7,591 ms and about 4.5 s")["printed"], {"7,591 ms": "prof", "about 4.5 s": "prof"})
        figures.printed(d, "step   mean (ms)\nforward   4546.9\nttft_seconds p50=0.05 p99=0.116\ntpot_seconds p99=0.0094\nqueue 0.6 ms\nread 364.02 GB/s", "more")
        self.assertEqual(figures.check(d, "about 4.5 s, 116 ms, 9.4 ms, about 0.6 ms, 364 GB/s, micro-batch 2 x 8 devices at 100% MFU").get("not_measured"), None)
        figures.printed(d, "p99_ms: 777", "show", ["python3 show.py", '{"p99_ms": 777}'])
        self.assertEqual(figures.check(d, "777 ms and 117 ms"), {"no_unit": {"777 ms": "show"}, "not_measured": ["117 ms"]})
        self.assertEqual(got["printed"], {"412 ms": "bench", "42%": "bench", "88 ms": "table", "200 ms": "table"})

    def test_help_and_old_logs_back_nothing(self):
        (self.p / "logs").mkdir()
        (self.p / "logs/old.log").write_text("p95 latency: 333 ms\n")
        os.utime(self.p / "logs/old.log", (1600000000, 1600000000))
        self.perf(self.P95)
        self.bash("./ctl bench --help", "usage: ctl bench\nExample output: p95 123 ms")
        self.bash("docker images", "REPOSITORY SIZE\nmyimg 4.5 GB")
        self.bash("cd logs && cat old.log", "p95 latency: 333 ms")
        self.assertEqual(figures.check(trace.folder(self.m), "123 ms, 4.5 GB and 333 ms"), {"not_measured": ["123 ms", "4.5 GB", "333 ms"]})

    def test_what_tools_print(self):
        wrk = ("Running 10s test @ http://localhost\n  Thread Stats   Avg   Stdev   Max   +/- Stdev\n    Latency 45.20ms 12.30ms 120.50ms 85.00%\n    Req/Sec 110.50 15.20 150.00 72.00%\n"
               "  1234 requests in 10.02s, 1.23MB read\nRequests/sec: 123.4")
        self.assertEqual(proof.parts(wrk, fields.read(wrk), "p99"), [])
        self.assertEqual(fields.read('Config: {"target_ms": 200, "timeout_ms": 5000}\np95 latency: 800 ms')["p95_latency"]["value"], 800)
        self.assertEqual(fields.read('done\n{"p95_ms": 5}\n'), {"p95_ms": {"value": 5, "unit": None}})
        hyper = "Benchmark 1: ./app\n  Time (mean ± σ):     1.234 s ±  0.015 s    [User: 1.100 s, System: 0.120 s]\n  Range (min … max):   1.210 s …  1.260 s    10 runs"
        self.assertEqual({k: v["value"] for k, v in fields.read(hyper).items() if v["unit"]}, {"time_mean": 1.234})

    def test_an_undo_reaches_what_it_names(self):
        open_ = [{"iteration": 1, "change": "./ctl set batch 8"}, {"iteration": 2, "change": "./ctl set prefetch 2"}]
        for did, back in (("./ctl reset-cache", []), ("./ctl revert prefetch", [2]), ("./ctl revert batch", [1]), ("./ctl reset", [1, 2]), ("./ctl undo", [2]), ("./ctl rollback 3", [2]), ("./ctl undo --all", [1, 2])):
            self.assertEqual([x["iteration"] for x in steps._undoes(did, open_)], back, did)

    def test_a_total_stands_only_while_it_holds(self):
        self.job(self.P95, (self.B, self.p95(400)), ("./ctl set a 1", "ok"), (self.B, self.p95(200)), ("./ctl set b 1", "ok"), (self.B, self.p95(500)))
        self.assertNotIn("together 2 times", self.report())
        self.assertIn("still in place", self.report())

    def test_a_second_request_gets_a_record_of_its_own(self):
        self.perf(self.P95)
        self.bash(self.B, self.p95(400))
        self.perf("increase throughput above 1000 req/s")
        self.assertEqual(self.m.raw()["goal_in_the_users_words"], "increase throughput above 1000 req/s")
        self.assertEqual(trace.rows(trace.folder(self.m)), [])
        self.assertEqual(len(list((self.m.root / "history").iterdir())), 1)

    def test_a_timer_of_claude_does_not_replace_the_users_benchmark(self):
        (self.p / "app.py").write_text("def parse_rows(x):\n    return x\n" + SLOW)
        self.perf("make app.py faster")
        self.bash("python3 run_it.py", '{"seconds": 10.3376, "answer": 5}')
        snippet = "python3 - <<'EOF'\nimport subprocess,time\nfor v in ('A', 'B'): pass\nEOF"
        self.bash(snippet, "vA 4.07 s\nvA2 4.17 s\nvB 1.98 s")
        self.assertIsNone(self.m.raw()["slo"].get("outcome_metric"))
        self.bash("python3 run_it.py", '{"seconds": 10.3376}')
        self.bash(snippet, "vA 4.07 s\nvB 1.98 s")
        self.assertEqual(self.m.raw()["slo"]["outcome_metric"], "seconds")
        self.bash(snippet, "incl 49.7%\nleaf 4.7%\nparse_rows 30%")
        self.assertEqual([p["name"] for r in trace.rows(trace.folder(self.m)) for p in r.get("parts") or [] if "s" not in p], ["parse_rows"])
        self.assertEqual(nudge.programs("cat > a.py <<'EOF'\nimport time\nEOF\npython3 a.py && python3 -c 'import time'").replace("\n", " ").split(), "cat > a.py <<'EOF' python3 a.py && python3 -c".split())

    def test_a_crash_that_the_shell_hides_measures_nothing(self):
        text = '{"p95_ms": 12}\nSegmentation fault (core dumped)'
        for tail in (" 2>&1 | tail -5", " || true", "; echo done"):
            with self.subTest(tail):
                self.setUp()
                got = self.job(self.P95, (self.B, self.p95(400)), ("./ctl set pool 1", "ok"), (self.B + tail, text), (self.B, self.p95(420)))
                self.assertEqual(got, [("reject", "p95_ms", 420)])

    def test_an_estimate_is_no_measurement(self):
        got = self.job(self.P95, (self.B, self.p95(400)), ("./ctl set pool 1", '{"dry_run": true, "before": {"p95_ms": 400}, "after": {"p95_ms": 150}}'), (self.B, self.p95(420)))
        self.assertEqual(got, [("reject", "p95_ms", 420)])

    def test_the_benchmark_after_a_change_goes_before_what_the_change_printed(self):
        got = self.job(self.P95, (self.B, self.p95(400)), ("./ctl set pool 1", '{"before": {"p95_ms": 400}, "after": {"p95_ms": 150}}'), (self.B, self.p95(420)))
        self.assertEqual(got, [("reject", "p95_ms", 420)])

    def test_a_wrapper_is_the_same_command_and_a_setting_is_not(self):
        for one, two in ((self.B, self.B + " | jq ."), (self.B, self.B + " | tee -a run.log"), ("docker exec -it web ./bench", "docker exec web ./bench"), (self.B, f"bash -c '{self.B}'")):
            self.assertEqual(trace.key(one), trace.key(two), two)
        got = self.job(self.P95, ("./ctl bench --requests 1000", self.p95(400)), ("./ctl set pool 8", "ok"), ("./ctl bench --requests 10", self.p95(180)))
        self.assertEqual(got, [("void", None, None)])
        self.assertIn("measured only with another command there ('./ctl bench --requests 10'), so not compared", self.report())

    def test_the_time_of_one_run_goes_before_the_time_of_the_call(self):
        (self.p / "prog.py").write_text(SLOW)
        (self.p / "bench.py").write_text("import json, subprocess, sys, time\nfor i in range(3):\n    t = time.perf_counter()\n    out = subprocess.run([sys.executable, 'prog.py'], capture_output=True, text=True).stdout\n"
                                         "    print(json.dumps({'trial': i, 'seconds': time.perf_counter() - t, 'answer': out}))\ntime.sleep(1)\n")
        self.perf("make prog.py faster")
        self.bash("python3 bench.py")
        self.edit("prog.py", FAST, why=self.WHY)
        self.edit("prog.py", FAST)
        self.bash("python3 bench.py")
        self.stop("done" + LAST, again=True)
        self.assertRegex(self.report(), r"\*\*seconds\*\*")
        self.assertEqual(json.loads((self.m.root / "verdicts" / "001.json").read_text())["verdict"], "accept")

    def test_a_slow_comparison_is_asked_for_before_single_runs_count(self):
        (self.p / "prog.py").write_text(SLOW)
        (self.p / "bench.py").write_text("import json, subprocess, sys, time\nt = time.perf_counter()\nout = subprocess.run([sys.executable, 'prog.py'], capture_output=True, text=True).stdout\n"
                                         "print(json.dumps({'seconds': time.perf_counter() - t, 'answer': out}))\ntime.sleep(1)\n")
        self.perf("make prog.py faster")
        self.bash("python3 bench.py")
        self.edit("prog.py", FAST, why=self.WHY)
        self.edit("prog.py", FAST)
        self.bash("python3 bench.py")
        with mock.patch.object(trace, "FAST_ENOUGH_S", 0):
            back, _ = trace.stop(self.m, "s", "done" + LAST, False)
            self.assertIn("finish", back)
            self.assertIn("started in the background", back)
            back, line = trace.stop(self.m, "s", "done" + LAST, False)
        self.assertIsNone(back)
        self.assertIn("seconds is", line)
        self.assertIn("too long for the end of a turn", self.report())
        self.assertNotIn("wall_seconds", self.report().split("## Every change")[0])

    def test_less_work_or_failed_answers_are_no_gain(self):
        def out(n, extra=(), text=""):
            return json.dumps({"p95_ms": n, **dict(extra)}) + text
        for first, then, why in (({"requests": 1000}, {"requests": 10}, "requests went from 1000 to 10"), ({}, {"simulated": True}, "simulated"), ({}, "\nNon-2xx or 3xx responses: 9000", "Non-2xx or 3xx responses: 9000"),
                                 ({}, "\nerror: connect ECONNREFUSED 127.0.0.1:8080", "ECONNREFUSED"), ({}, "\nRuntimeError: CUDA out of memory.", "out of memory")):
            with self.subTest(why):
                self.setUp()
                got = self.job(self.P95, (self.B, out(400, first)), ("./ctl set pool 8", "ok"), (self.B, out(12, text=then) if isinstance(then, str) else out(12, then)))
                self.assertEqual([x[0] for x in got], ["void"])
                self.assertRegex(self.report(), "not the same work as at the start: .*" + re.escape(why))
        for text in ("errors: 0\nerror: none", "retry policy: on error, back off", '{"error": null}', "error: 0.01"):
            self.assertEqual(trace.signs_of_failure(text), {}, text)
        self.setUp()  # a faster system serves more in the same time, and queries that are no longer needed are the gain itself
        got = self.job(self.P95, (self.B, out(400, {"requests": 1000, "db_queries": 900})), ("./ctl set pool 8", "ok"), (self.B, out(180, {"requests": 2200, "db_queries": 10})))
        self.assertEqual(got, [("accept", "p95_ms", 180)])

    def test_another_command_that_contradicts_a_change(self):
        got = self.job(self.P95, (self.B, self.p95(400)), ("./ctl set pool 8", "p95_ms 400 -> 150"), ("./ctl stats --json", self.p95(420)))
        self.assertEqual([x[0] for x in got], ["void"])

    def test_a_row_of_a_profile_that_covers_little_is_not_the_largest_part(self):
        table = ("   1200 function calls in 0.812 seconds\n\n   ncalls  tottime  percall  cumtime  percall filename:lineno(function)\n     4000    0.019    0.000    0.019    0.000 {method 'lower' of 'str' objects}\n"
                 "        1    0.012    0.012    0.800    0.800 app.py:3(run)\n")
        self.perf("p95 latency must be under 200 ms")
        self.bash("python3 -m cProfile -s tottime app.py | head -20", table)
        self.assertEqual(proof._sized(trace.rows(trace.folder(self.m)), 9, 0), ([], []))
        self.bash("python3 phases.py", "read: 0.10 s\nsort: 0.18 s\nwrite: 0.11 s")
        self.bash("python3 -m cProfile -s tottime app.py | head -20", table)
        self.assertEqual(proof._sized(trace.rows(trace.folder(self.m)), 9, 0)[0][0]["name"], "sort")
        self.bash("python3 -m cProfile -s tottime other.py | head -20", table.replace("0.019    0.000    0.019", "0.619    0.000    0.619"))
        self.assertIn("lower", proof._sized(trace.rows(trace.folder(self.m)), 9, 0)[0][0]["name"])

    TRIALS = staticmethod(lambda s: "".join(json.dumps({"trial": i, "seconds": s + i / 1e6, "answer": "42"}) + "\n" for i in range(5)))

    def program(self, *steps, after_first=None):
        """A program whose benchmark cannot run again at the end, so only Claude's own runs count. A step is a number (the program is edited to it) or (command, output)."""
        for f in ("bench.py", "other.py"):
            (self.p / f).write_text("import sys\nsys.exit('refused')\n")
        (self.p / "app.py").write_text("print(0)\n")
        self.perf("make app.py faster")
        for x in steps:
            if isinstance(x, int):
                self.edit("app.py", f"print({x})\n", why=self.WHY)
                self.edit("app.py", f"print({x})\n")
            else:
                self.bash(*x)
        self.stop("done" + LAST, again=True)
        self.stop("done" + LAST, again=True)
        return (self.m.root / "reports" / "report.md").read_text()

    def test_a_total_starts_at_the_original(self):
        a, b = "python3 bench.py", "python3 other.py"
        text = self.program((a, self.TRIALS(0.009)), 1, (b, self.TRIALS(0.004)), 2, (b, self.TRIALS(0.003)))
        self.assertNotIn("at the start,", text)
        self.assertIsNone(trace.gain(self.m))
        self.setUp()  # the command of the original ran on the last version too: that one counts, though the other ran more often
        text = self.program((a, self.TRIALS(0.009)), 1, (b, self.TRIALS(0.004)), (b, self.TRIALS(0.004)), 2, (b, self.TRIALS(0.003)), 3, (b, self.TRIALS(0.002)), (a, self.TRIALS(0.001)))
        self.assertIn("0.009002 s at the start, 0.001002 s at the end", text)

    def test_a_record_that_goes_on_after_a_comparison_names_no_new_total(self):
        self.perf("make app.py faster")
        d = trace.folder(self.m)
        (d / "begun.json").write_text(json.dumps(dict(json.loads((d / "begun.json").read_text()), proven={"metric": "seconds", "unit": "s", "original": 2.25, "best": 0.45, "times_better": 5.0})))
        for s, n in ((0.4543, 1), (0.3242, 2)):  # the original ran in the record before this one
            with open(d / "log.jsonl", "a") as f:
                f.write(json.dumps({"cmd": "python3 bench.py", "key": "python3 bench.py", "version": n, "changes": 0, "values": {"seconds": {"value": s, "unit": "s"}}}) + "\n")
        self.assertIsNone(trace.gain(self.m))
        text = trace.report(self.m)
        self.assertNotIn("at the start,", text)
        self.assertIn("seconds 2.25 s before, 0.45 s after, 5 times better", text)

    def test_what_perfctl_says_of_the_disk_is_no_measurement(self):
        warning = "perfctl: preflight warning: /home/me/work has 16.4 GB free: model downloads and caches may fill it.\n"
        text = self.program(("python3 bench.py", warning + self.TRIALS(0.009)), 1, ("python3 bench.py", warning), ("python3 bench.py", warning + self.TRIALS(0.008)))
        d = self.m.root / "trace" / "001"
        self.assertEqual({k for r in trace.rows(d) for k in r.get("values") or {}}, {"trial", "seconds"})
        self.assertNotIn("16.4", (d / "figures.json").read_text() if (d / "figures.json").exists() else "")
        self.assertIn("**seconds**: 0.009002 s at the start, 0.008002 s at the end", text)

    def test_a_failed_run_is_not_a_fast_one(self):
        self.program(("python3 bench.py", "42\n"), 1)
        d = self.m.root / "trace" / "001"
        rows = [{"cmd": "x", "key": "x", "version": n, "changes": 0, "ms": ms, **({"failed": True} if n else {})} for n, ms in ((0, 5000), (1, 150))]
        (d / "log.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertEqual([r["version"] for r in trace._counting(d, trace.WALL)], [0])

    def test_a_timer_outside_the_project_comes_along(self):
        away = self.p.parent / "timers"
        away.mkdir()
        (self.p / "app.py").write_text(SLOW)
        (away / "parts.py").write_text(f"import subprocess, sys\nout = subprocess.run([sys.executable, 'app.py'], capture_output=True, text=True, cwd={str(self.p)!r}).stdout\n"
                                       f"print('same' if out == open({str(away / 'first.txt')!r}).read() else 'other', 'load 0.2 s, sum 0.1 s')\n")
        self.perf("make app.py faster")
        self.bash(f"python3 app.py > {away}/first.txt")
        self.bash(f"python3 {away}/parts.py")
        self.edit("app.py", FAST, why=self.WHY)
        self.edit("app.py", FAST)
        self.bash(f"python3 {away}/parts.py")
        shutil.rmtree(away)
        to = self.p.parent / "again"
        r = self.perfctl("reproduce", "--to", str(to))
        self.assertIn("parts.py", r.stdout, r.stderr)
        shutil.move(to, to := self.p.parent / "moved")
        r = subprocess.run(["bash", str(to / "steps.sh"), "yes"], capture_output=True, text=True)
        self.assertNotIn("ended with", r.stdout, r.stderr)
        self.assertEqual(r.stdout.count("same load"), 2, r.stdout + r.stderr)
        self.assertFalse(away.exists())


if __name__ == "__main__":
    unittest.main()
