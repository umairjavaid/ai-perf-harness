"""Eighth independent review (D-037): the record that opens itself, the provisional goal, the first specialist, live users."""
import argparse
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import perfctl  # noqa: E402
from aiperf import ending, fields, liveload, light, nextstep, nudge, report, specialist  # noqa: E402
from aiperf.state import Mission, append_jsonl, confirmed_hash, recipe_hash, write_json  # noqa: E402

OUT = {"stdout": '{"p95_ms": 41}'}


def mission_at(perf: Path, system=True, status="active", slo_target=80.0):
    raw = {"title": "training steps wait for storage", "mode": "light", "status": status, **({"in_system": True} if system else {}),
           "slo": {"outcome_metric": "step_ms", "direction": "lower", "unit": "ms", "target": slo_target},
           "guards": [{"name": "completed", "kind": "min", "limit": 200}], "thresholds": {}, "budget": {},
           "constraints": {"work_to_keep": ["all data"]}}
    write_json(perf / "mission.json", raw)
    return raw, Mission(perf)


def provisional(perf: Path, baseline=False):
    raw, m = mission_at(perf)
    write_json(perf / "approvals" / "mission.json", {"provisional": {"hash": confirmed_hash(raw)}})
    if baseline:
        write_json(perf / "baseline.json", {"iteration": 0, "metric": "step_ms", "direction": "lower", "unit": "ms", "median": 100.0,
                                            "noise_pct": 0.5, "set_at": "2026-01-01T00:00:00+00:00"})
    return m


class ReviewEighthTest(unittest.TestCase):
    def test_a_change_behind_a_wrapper_is_not_taken_for_a_measurement(self):
        # D-037: the hook takes no measuring command out of a line that changes something first, and a command that changes the
        # system must not become the one `measure` repeats. `docker exec`, `ssh` and `timeout` run the change inside them.
        for cmd in ("docker exec c ./jobctl set workers=4", "ssh host ./jobctl set workers=4"):
            self.assertEqual(nudge._measures(cmd, OUT), ("", []), cmd)
        for line in ("docker exec c ./jobctl set workers=4; ./jobctl bench", "timeout 10 ./jobctl set workers=4; ./jobctl bench"):
            self.assertEqual(nudge._measures(line, OUT), ("", []), line)

    def test_a_change_word_outside_the_first_words_still_closes_the_line(self):
        # D-037: a line that changes something first (`sed -i`, `rm`, ...) yields no measuring command; only a short word list at
        # tokens[1:3] is checked now, so `sed -i` before the benchmark is missed.
        for line in ("sed -i s/1/2/ app.py; ./jobctl bench", "rm -f old.tmp; ./jobctl bench"):
            self.assertEqual(nudge._measures(line, OUT), ("", []), line)

    def test_a_rate_in_thousands_is_scaled(self):
        # wrk prints `Req/Sec 1.23k` and fio `IOPS=12.3k`; 1.23k is 1230, not 1.23. A number in the record must be the number printed.
        found = fields.read("Requests/sec: 1.23k\n")
        self.assertEqual(found["requests_sec"]["value"], 1230.0)

    def test_a_p99_request_does_not_take_the_average_latency(self):
        # wrk prints the average on the `Latency` row and the percentile on a `99% 45.67ms` row. A goal that asks for p99 must
        # not be matched to the average: either read p99 or leave the record closed.
        text = "    Latency    12.34ms   2.11ms   45.67ms   91.20%\n     99%    45.67ms\n"
        found = fields.read(text)
        name, _ = fields.pick("bring p99 latency under 30 ms", nudge.wanted("bring p99 latency under 30 ms"), found, [])
        self.assertTrue(name is None or found[name]["value"] == 45.67, (name, found))

    def test_min_avg_max_is_not_the_min_or_the_median(self):
        # `min/avg/max = 1.2/3.4/5.6 ms` holds three statistics. A goal asking for max must not get 1.2 (the min, captured by
        # SINGLE when there are no spaces around `/`) or 3.4 (the median, captured by LIST when there are spaces).
        for text in ("latency min/avg/max = 1.2/3.4/5.6 ms\n", "latency min/avg/max = 1.2 / 3.4 / 5.6 ms\n"):
            found = fields.read(text)
            name, _ = fields.pick("cut max latency", None, found, [])
            self.assertTrue(name is None or found[name]["value"] == 5.6, (text, name, found))

    def test_a_percent_target_is_kept(self):
        # A goal in a share field (`CPU under 50%`, `95 percent`) has its target in the start line; `tokens("%")` is empty, so
        # `fields.target` drops it and the record says no number was asked for.
        self.assertEqual(fields.target("under 50%", "cpu_usage", "%", False), ["--target", "50"])
        self.assertEqual(fields.target("at least 95 percent", "hit_rate", "%", True), ["--target", "95"])

    def test_a_target_is_not_invented_when_the_field_has_no_unit(self):
        # JSON fields carry no unit. `p95_latency` does not say seconds, so converting "under 50 ms" to 0.05 assumes a unit;
        # such a field must be left without a target rather than get a wrong one.
        self.assertEqual(fields.target("under 50 ms", "p95_latency", None, False), [])

    def test_a_target_written_as_from_one_number_to_another_is_kept(self):
        # "from 900 ms to 300 ms" gives a target of 300 ms. TARGET knows "down to" but not plain "to" after "from".
        said = nudge.wanted("cut p95 from 900 ms to 300 ms")
        self.assertIsNotNone(said)
        self.assertIn("300", said)

    def test_a_goal_that_ends_a_provisional_goal_is_not_told_to_go_on(self):
        # Changing the budget after a provisional measurement ends the provisional mark (D-037). `next` must ask for the user's
        # confirmation, not tell Claude to run `measure` now, which `_go_on_provisionally` refuses.
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / ".perf"
            raw, m = mission_at(perf)
            old = dict(raw, slo=dict(raw["slo"], target=100.0))
            write_json(perf / "approvals" / "mission.json", {"provisional": {"hash": confirmed_hash(old), "slo": old["slo"]}})
            write_json(perf / "baseline.json", {"iteration": 0, "metric": "step_ms", "direction": "lower", "unit": "ms", "median": 100.0,
                                                "noise_pct": 0.5, "set_at": "2026-01-01T00:00:00+00:00"})
            with mock.patch.dict(os.environ, {"AIPERF_FLAG_PROVISIONAL_GOAL": "on"}):
                step = nextstep.decide(m)
            self.assertNotIn("do not wait", step["why"].lower())
            self.assertIn("confirm-slo", step["why"])

    def test_a_report_without_a_baseline_still_says_nobody_confirmed(self):
        # D-037: every report says that nobody confirmed the goal. The line lives inside `if first and base`, so a mission closed
        # before its baseline was set does not say it.
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("never confirmed", report.build(provisional(Path(tmp) / ".perf")).lower())

    def test_the_last_line_before_a_baseline_says_nobody_confirmed(self):
        # D-037: the last line of the turn says nobody confirmed the goal. The provisional sentence is only added in the branch
        # that has a baseline, so an open provisional record with no baseline omits it.
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / ".perf"
            m = provisional(perf)
            with mock.patch.dict(os.environ, {"AIPERF_MEMORY_DIR": str(Path(tmp) / "store")}):
                nudge.watch("s1", "/perf make it faster")
                line = ending.tell(m, "s1", "") or ""
            self.assertIn("never confirmed", line.lower())

    def test_the_flag_off_lifts_a_provisional_goal(self):
        # D-037: AIPERF_FLAG_PROVISIONAL_GOAL=off brings the wait back. state.mission() ignores the flag, so an existing mark still works.
        with tempfile.TemporaryDirectory() as tmp:
            m = provisional(Path(tmp) / ".perf", baseline=True)
            with mock.patch.dict(os.environ, {"AIPERF_FLAG_PROVISIONAL_GOAL": "off"}):
                mi = m.mission()
            self.assertFalse(mi.get("provisional"))
            self.assertFalse(mi.get("may_work"))

    def test_a_guide_chosen_before_the_measurement_names_its_specialist(self):
        # `start --guide slow-storage` notes the guide before the baseline exists (version None); after the baseline (iteration 0),
        # `guided(..., ever=False)` drops it, so the first measurement names profiling-triage instead of slow-storage's agent.
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        perf = Path(t.name) / "project" / ".perf"
        raw, m = mission_at(perf)
        write_json(perf / "approvals" / "mission.json", {"slo_confirmed": {"by": "u", "at": "2026-01-01T00:00:00+00:00", "hash": confirmed_hash(raw), "slo": raw["slo"]}})
        write_json(perf / "recipes" / "main.json", {"command": ["jobctl", "bench"], "device": "cpu"})
        light.note_guide(m, "slow-storage")
        write_json(perf / "baseline.json", {"iteration": 0, "metric": "step_ms", "direction": "lower", "unit": "ms", "median": 1000.0,
                                            "noise_pct": 0.5, "set_at": "2026-01-01T00:00:00+00:00"})
        self.assertEqual((specialist.due(m) or {}).get("agent"), "data-pipeline")

    def test_an_unrelated_agent_is_not_counted_as_a_specialist_call(self):
        # D-032/D-037: at most three specialist calls, and the first measurement names profiling-triage. `calls` counts every
        # aiperf agent, so an unrelated call (here the report writer) stops the first specialist from being named at all.
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        perf = Path(t.name) / "project" / ".perf"
        raw, m = mission_at(perf)
        write_json(perf / "approvals" / "mission.json", {"slo_confirmed": {"by": "u", "at": "2026-01-01T00:00:00+00:00", "hash": confirmed_hash(raw), "slo": raw["slo"]}})
        write_json(perf / "recipes" / "main.json", {"command": ["jobctl", "bench"], "device": "cpu"})
        write_json(perf / "baseline.json", {"iteration": 0, "metric": "step_ms", "direction": "lower", "unit": "ms", "median": 1000.0,
                                            "noise_pct": 0.5, "set_at": "2026-01-01T00:00:00+00:00"})
        append_jsonl(perf / "delegations.jsonl", {"phase": "requested", "subagent_type": "aiperf:explainer-report", "at": "2026-01-01T00:00:10+00:00"})
        self.assertEqual((specialist.due(m) or {}).get("agent"), "profiling-triage")

    def test_an_outside_change_needs_confirmation_under_a_provisional_goal(self):
        # A provisional goal works only on what perfctl can put back. `check --outside` changes something outside the project
        # that perfctl cannot undo, so it must be refused before any timing until the user confirms the goal.
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        project = Path(t.name) / "project"
        perf = project / ".perf"
        raw, m = mission_at(perf, system=False)
        write_json(perf / "approvals" / "mission.json", {"provisional": {"hash": confirmed_hash(raw)}})
        recipe = {"command": ["python3", "app.py"], "device": "cpu", "outcome_metric": "step_ms", "unit": "ms"}
        recipe_file = perf / "recipes" / "main.json"
        write_json(recipe_file, recipe)
        run = {"recipe_hash": recipe_hash(recipe, recipe_file), "outcome": {"metric": "step_ms", "values": [100.0, 100.0, 100.0]},
               "guards": {"completed": 200}}
        write_json(perf / "runs" / "base.json", run)
        write_json(perf / "baseline.json", {"iteration": 0, "metric": "step_ms", "direction": "lower", "unit": "ms", "median": 100.0,
                                            "noise_pct": 0.5, "recipe_hash": run["recipe_hash"], "source_run": str(perf / "runs" / "base.json"),
                                            "guards": run["guards"]})
        write_json(perf / "left.json", {"version": 0, "unexplained": 0.4, "parts": [{"name": "wait", "share": 0.6, "measured": True, "why": None}]})
        (project / "app.py").write_text("print(42)\n")
        a = argparse.Namespace(change="faster", part=["wait"], why=None, less="none", does=[], untimed=None, build=None,
                               outside=True, because=None, data=None, time=None, close=False, json=False)
        with mock.patch.object(perfctl, "_light_capture", side_effect=AssertionError("a change that cannot be undone was timed")):
            with self.assertRaises(SystemExit):
                perfctl._check(a, m)

    def test_negated_live_statements_are_not_live(self):
        # NOT_LIVE intends to see "n't", but its word boundary before n't cannot match inside doesn't/isn't. A sentence that says
        # the system does not serve live users must not mark it live.
        for text in ("It doesn't serve live users.", "This service isn't handling production traffic."):
            self.assertIsNone(liveload.says_live(text), text)

    def test_user_statements_of_live_users_are_seen(self):
        # Ordinary ways a user says the system serves live users; production users/traffic and "it's live" are real statements
        # that SERVES/NAMED miss (a hint is not a refusal).
        for text in ("It's live in production.", "Production users are hitting the endpoint.",
                     "The endpoint receives production traffic around the clock.", "Customers are using the API right now."):
            self.assertIsNotNone(liveload.says_live(text), text)

    def test_output_statements_of_live_users_are_seen(self):
        # Ordinary status output that says the system is live; shows_live checks a short key list and status/`is` phrases,
        # so `status: live` and `live traffic is 40 req/s` are missed and a benchmark is allowed.
        for text in ("status: live\n", "live traffic is 40 req/s\n"):
            self.assertIsNotNone(liveload.shows_live("./svcctl status", text), text)

    def test_what_the_repairs_must_not_take_away(self):
        for line, run in (("docker exec c ./x bench", "docker exec c ./x bench"), ("time ./x bench", "./x bench"), ("./x bench | tee o.log; echo done", "./x bench"),
                          ("ls /tmp && ./x bench", "./x bench"), ("(cd /x; ./x bench)", ""), ("echo 8 | tee /proc/a; ./x bench", ""), ("ssh h 'sed -i s/a/b/ f'; ./x bench", "")):
            self.assertEqual(nudge._measures(line, OUT)[0], run, line)
        for text, want in (("cut p95 from 900 ms to 300 ms", "to 300 ms"), ("p95 went from 300 ms to 900 ms. Make it faster", None), ("use at least 20% less CPU", "at least 20% less")):
            self.assertEqual(nudge.wanted(text), want, text)
        self.assertEqual(fields.target("at least 20% less", "cpu_usage", "%", False), [])
        for text, name, value in (("99% in 0.0450 secs", "p99", 0.045), ("rtt min/avg/max/mdev = 1.2/3.4/5.6/0.1 ms", "rtt_max", 5.6), ("memory: 512M", "memory", 512), ("IOPS=12.3k, BW=48.1MiB/s", "iops", 12300)):
            self.assertEqual(fields.read(text)[name]["value"], value, text)
        for text, live in (("Don't load-test it, it serves live users", True), ("I'm not sure why, it serves live users", True), ("Make it ready before it's live", False), ("It can't handle real users yet", False),
                           ("The status is not live", False), ("It's slow when real traffic is hitting the service", False)):
            self.assertEqual(bool(liveload.says_live(text)), live, text)

    # --- general faults of the third round of model sessions ---

    def test_a_list_of_causes_is_read_and_a_run_still_puts_load(self):
        self.assertIsNone(liveload.puts_load("./svc causes load"))
        self.assertTrue(liveload.puts_load("./svc run causes load"))
        hint = liveload.hint("It is slow under real traffic. Fix it")
        self.assertIn("make the change they asked for", hint)
        self.assertIn("needs their yes", hint)

    def test_a_reason_says_whether_the_gain_was_small_or_the_rounds_uneven(self):
        def why(rounds):
            runs = [{"outcome": {"values": [r[k] for r in rounds]}, "rounds": [{"before": b, "after": a} for b, a in rounds]} for k in (0, 1)]
            res = light.judge(*runs, {"noise_multiple": 2, "min_effect_pct": 5}, "lower", [], None)
            self.assertEqual(res["verdict"], "reject")
            return res["reason"]
        self.assertIn("rounds differ too much", why([(100, 60), (100, 110), (100, 70), (100, 108)]))
        self.assertIn("under the smallest one", why([(100, 98), (100, 97), (100, 98), (100, 97)]))

    def test_an_earlier_mission_can_be_looked_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / ".perf"
            (perf / "history/001/reports").mkdir(parents=True)
            (perf / "history/001/reports/report.md").write_text("x")
            self.assertEqual(light.earlier_records(Mission(perf)), [str(perf / "history/001/reports/report.md")])


if __name__ == "__main__":
    unittest.main()
