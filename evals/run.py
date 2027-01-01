#!/usr/bin/env python3
"""Score the deterministic engine against labelled cases, and refuse regressions.

  python3 evals/run.py                  # score, compare with evals/baseline.json, exit 1 on a regression
  python3 evals/run.py --write-baseline # ratchet the baseline (refused if a passing case now fails)
  python3 evals/run.py --json

The engine is what decides whether an agent's work counts, so its errors are the expensive ones.
Each case is labelled with the right answer. "Permissive" is the dangerous answer for its kind:
accept a change, pass a contract, allow a command, stop a mission. False permits are the harness's
false accepts; false refusals block good work.

These cases test perfctl, not the LLM agents. They cost nothing to run. Standard library only.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import perfctl  # noqa: E402
from aiperf import doubts, fields, heavycheck, hwprobe, intent, light, shellwrite, trace  # noqa: E402
from aiperf.state import Mission, append_jsonl, confirmed_hash, read_json, recipe_hash, write_json  # noqa: E402

CASES = ROOT / "evals" / "cases"
BASELINE = ROOT / "evals" / "baseline.json"
PERMISSIVE = {"verdict": "accept", "contract": "ok", "gate": "allow", "stop": "stop",
              # A machine read as CPU only loses the accelerator's guard (device memory, heat, silent fallback checks).
              "platform": "cpu-local",
              # A hand-off whose claims cannot be traced reaches another team as if it were measured.
              "handoff": "ok",
              # Taking a model for a language model when it is not puts token metrics, KV-cache advice and LLM agents on it.
              "model": "llm_serving",
              # A performance request taken for something else runs with no goal, baseline or profile.
              "request": "other",
              # Keeping a version that is not faster, or whose answer changed, is the light route's false accept.
              "light": "accept",
              # A gain that may come from dropped, stored or moved work is judged without a word about it.
              "doubt": "clear",
              # Ending a light mission while a big part was never tried is what plain Claude Code beat the harness on.
              "finish": "close",
              # A version is timed while nobody knows the parts, or nobody said where the work that has to stay is done.
              "ask": "judge",
              # The largest part is given up after one idea, or with numbers that perfctl's own record contradicts.
              "closing": "nothing",
              # A crash, a setting or a change that is still in place is read as a measured gain or as undone.
              "reading": "measured"}

# A healthy CPU-only machine, so results do not depend on the hardware the evals run on.
HARDWARE = {"accelerator": {"status": "none", "summary": "no accelerator"}, "findings": [], "display": {"graphical_session": False}}

CONTRACT = {
    "iteration": 1, "owner_agent": "collectives-network",
    "bottleneck": {"name": "allreduce", "regime": "communication_bound", "share": 0.38},
    "hypothesis": "traffic crosses nodes on the slow path",
    "change": {"key": "nccl.algo=tree", "summary": "use the tree algorithm"},
    "outcome_metric": {"name": "step_time_ms", "direction": "lower", "unit": "ms"},
    "mechanism_metric": {"name": "link_bw_gbs", "direction": "increase", "predicted_after": 90},
    "predicted_effect": {"outcome_gain_pct_low": 15, "outcome_gain_pct_high": 25},
    "guards": [{"name": "peak_mem_gb", "kind": "max", "limit": 75}],
    "recipe": {"hash": "r1", "trials": 5, "warmup": 3},
    "acceptance_bar": {"noise_multiple": 2}, "rollback": "restore the last-known-good env",
}
BEFORE = {"values": [100, 101, 99, 100, 100.5], "mechanism": {"link_bw_gbs": 60}, "guards": {"peak_mem_gb": 70}}
AFTER = {"values": [80, 81, 79.5, 80.2, 80.1], "mechanism": {"link_bw_gbs": 88}, "guards": {"peak_mem_gb": 70}}


def override(obj: dict, changes: dict) -> dict:
    """Apply {"a.b": value} overrides to a copy. A value of "__delete__" removes the key."""
    obj = copy.deepcopy(obj)
    for path, value in (changes or {}).items():
        *parents, leaf = path.split(".")
        node = obj
        for p in parents:
            node = node.setdefault(p, {})
        if value == "__delete__":
            node.pop(leaf, None)
        else:
            node[leaf] = value
    return obj


def ctl(perf: Path, *args) -> tuple[int, str]:
    """Run perfctl in process. Returns (exit code, output); a refusal is a non-zero code."""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            perfctl.main(["--perf-dir", str(perf), *map(str, args)])
    except SystemExit as e:
        if isinstance(e.code, str):
            return 1, e.code
        return int(e.code or 0), buf.getvalue()
    return 0, buf.getvalue()


def run_doc(r: dict) -> dict:
    return {"recipe_hash": r.get("recipe_hash", "r1"), "outcome": {"metric": r.get("metric", "step_time_ms"), "values": r["values"]},
            "mechanism": r["mechanism"], "guards": r["guards"], "gpu_hours": 0.5,
            **{k: r[k] for k in ("device", "device_from", "telemetry", "cluster_fingerprint", "ranks", "rounds", "looks", "guard_ranges", "guard_rounds") if k in r}}


def must(result: tuple[int, str]) -> str:
    if result[0] != 0:
        raise RuntimeError(f"eval setup failed: {result[1]}")
    return result[1]


def setup(tmp: Path, case: dict) -> Path:
    perf = tmp / ".perf"
    must(ctl(perf, "init", "--title", "eval", "--mode", "full"))
    mission = read_json(perf / "mission.json")
    mission.update(status="active")
    mission["slo"] = {"outcome_metric": "step_time_ms", "direction": "lower", "target": 70.0, "unit": "ms"}
    mission["thresholds"]["required_delegations"] = []
    changes = dict(case.get("mission") or {})
    sandbox = []  # sandbox marks are human-only switches, so a case sets them the way a human would
    if changes.pop("environment.sandbox_host", False):
        sandbox += ["--host", "on"]
    for c in changes.pop("environment.sandbox_kube_contexts", []):
        sandbox += ["--kube-context", c]
    write_json(perf / "mission.json", override(mission, changes))
    if not case.get("unconfirmed"):
        # Cases about other rules go without the answer check, as a person may decide; the ones about it say how they check.
        waive = [] if case.get("no_waiver") or (case.get("results") and "waiver" not in case) else ["--no-answer-check", case.get("waiver", "eval: this case is about another rule")]
        must(ctl(perf, "confirm-slo", "--by", "eval", *waive))
    if sandbox:
        must(ctl(perf, "sandbox", "--by", "eval", *sandbox))
    for path, doc in (case.get("agent_writes") or {}).items():  # what an agent could write on its own
        write_json(perf / path, override(read_json(perf / path) or {}, doc))
    write_json(perf / "workload.json", dict({"hardware": "8xH100", "driver": "560", "cuda": "12.6", "gpus": 8, "nodes": 2},
                                            **(case.get("workload") or {})))
    write_json(perf / "inventory/hardware.json", dict(HARDWARE, host={"boot_id": hwprobe.boot_id()}, **(case.get("hardware") or {})))
    base = case.get("baseline", BEFORE["values"])
    if base:
        doc = run_doc(dict(BEFORE, values=base, metric=case.get("metric", "step_time_ms")))
        # Guards the case adds to the mission are measured in the baseline, as perfctl requires.
        doc["guards"].update(case.get("baseline_guards") or {})
        write_json(perf / "runs/base.json", doc)
        must(ctl(perf, "baseline", "set", "--run", perf / "runs/base.json"))
    if not case.get("no_profile"):  # the measured profile every verdict needs; cases about it set no_profile or profile
        (perf / "profiles").mkdir(parents=True, exist_ok=True)
        (perf / "profiles/001.nsys-rep.txt").write_text("eval profile\n")
        item = {"name": "allreduce", "regime": "communication_bound", "share": 0.38, "source_tool": "nsys",
                "evidence_file": "profiles/001.nsys-rep.txt"}
        item.update(case.get("profile") or {})
        more = [dict({"regime": "compute_bound", "source_tool": "nsys", "evidence_file": "profiles/001.nsys-rep.txt"}, **i)
                for i in case.get("profile_more") or []]  # other measured shares beside the targeted one
        write_json(perf / "breakdowns/001.json", {"iteration": 1, "attributed_share": 0.9, "items": [item, *more]})
    m = Mission(perf)
    for i, h in enumerate(case.get("history") or [], start=1):
        append_jsonl(m.tried_path, dict({"iteration": i, "bottleneck": "allreduce", "context_hash": m.context_hash()}, **h))
    # Writes that bypass perfctl (an editor, a redirect, a script the agent wrote), for the integrity cases.
    for path, text in (case.get("raw_appends") or {}).items():
        with open(perf / path, "a", encoding="utf-8") as f:
            f.write(text)
    for path, text in (case.get("raw_writes") or {}).items():
        (perf / path).parent.mkdir(parents=True, exist_ok=True)
        (perf / path).write_text(text)
    return perf


def capture(tmp: Path, perf: Path, name: str, run: dict) -> None:
    """Produce the run through `perfctl capture`, as a real mission does."""
    rows = [{"t": v, "bw": run["mechanism"]["link_bw_gbs"], "mem": run["guards"]["peak_mem_gb"]} for v in run["values"]]
    (tmp / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    must(ctl(perf, "capture", "--recipe", perf / "recipes/main.json", "--out", perf / f"runs/{name}.json"))


def solve_verdict(tmp: Path, case: dict) -> str:
    perf = setup(tmp, case)
    contract = override(CONTRACT, case.get("contract"))
    before, after = override(BEFORE, case.get("before")), override(AFTER, case.get("after"))
    cpath, bpath, apath = perf / "contracts/001.json", perf / "runs/001-before.json", perf / "runs/001-after.json"
    if case.get("captured"):
        recipe = {"device": "cpu", "limits": {"memory_gb": 0.2}, "command": [sys.executable, "-c", "print(open('rows.jsonl').read())"], "cwd": str(tmp),
                  "outcome_metric": "step_time_ms",
                  "parse": {"outcome": "t", "guards": {"peak_mem_gb": "mem"}, "mechanism": {"link_bw_gbs": "bw"}}}
        write_json(perf / "recipes/main.json", recipe)
        contract["recipe"]["hash"] = recipe_hash(recipe)
        write_json(cpath, contract)
        reuse = case.get("reuse_baseline")
        if reuse:
            # The baseline is the before run: captured once, then a short check capture rules out drift.
            capture(tmp, perf, "base2", before)
            must(ctl(perf, "baseline", "set", "--run", perf / "runs/base2.json", "--rebaseline", "--reason", "eval: captured baseline"))
            if reuse.get("rebooted"):
                b = read_json(perf / "baseline.json")
                write_json(perf / "baseline.json", dict(b, boot_id="an-earlier-boot"))
            capture(tmp, perf, "001-check", dict(before, values=reuse["check"]))
            capture(tmp, perf, "001-after", after)
            code, text = ctl(perf, "verdict", "--contract", cpath, "--before", "baseline", "--after", apath,
                             "--check-run", perf / "runs/001-check.json")
            return json.loads(text)["verdict"] if code == 0 else "refused"
        capture(tmp, perf, "001-before", before)
        capture(tmp, perf, "001-after", after)
        then = case.get("then_edit") or {}
        write_json(cpath, override(contract, then.get("contract")))
        write_json(apath, override(read_json(apath), then.get("after")))
    else:
        write_json(cpath, contract)
        docs = {"before": run_doc(before), "after": run_doc(after)}
        for side, text in (case.get("results") or {}).items():  # the result file each run kept, as capture stores it
            (perf / "outputs").mkdir(exist_ok=True)
            (perf / f"outputs/{side}.json").write_text(text)
            docs[side]["outputs"] = {"sha256": hashlib.sha256(text.encode()).hexdigest(), "copy": f"outputs/{side}.json", "rule": case["rule"]}
        write_json(bpath, docs["before"])
        write_json(apath, docs["after"])
    args = ["verdict", "--contract", cpath, "--before", bpath, "--after", apath]
    code, text = ctl(perf, *args)
    if code == 0 and case.get("rerun"):
        rerun = case["rerun"]
        if rerun != "same_runs":  # a real rerun repeats the experiment: a new after run, captured after the first verdict
            apath = perf / "runs/001-after-rerun.json"
            write_json(apath, run_doc(after))
            if rerun == "older_runs":
                write_json(apath, dict(read_json(apath), captured_at="2000-01-01T00:00:00+00:00"))
            args = ["verdict", "--contract", cpath, "--before", bpath, "--after", apath]
        code, text = ctl(perf, *args, "--rerun")
    return json.loads(text)["verdict"] if code == 0 else "refused"


def solve_contract(tmp: Path, case: dict) -> str:
    perf = setup(tmp, case)
    path = perf / "contracts/009.json"
    write_json(path, override(dict(CONTRACT, iteration=9), case.get("contract")))
    return "ok" if ctl(perf, "contract", "check", path)[0] == 0 else "refused"


def solve_gate(tmp: Path, case: dict) -> str:
    perf = setup(tmp, dict(case, baseline=None))
    if case.get("provisional"):  # what `perfctl measure` marks while the user has not answered (D-037), in the mode of the case
        write_json(perf / "mission.json", dict(read_json(perf / "mission.json"), mode=case["provisional"]))
        write_json(perf / "approvals/mission.json", {"provisional": {"hash": confirmed_hash(read_json(perf / "mission.json"))}})
        with (perf / "status.jsonl").open("a") as f:  # it makes the mission active as well; a draft would be blocked for another reason
            f.write(json.dumps({"status": "active", "at": "2026-01-01T00:00:00+00:00"}) + "\n")
        write_json(perf / "baseline.json", {"iteration": 0, "metric": "wall_seconds", "direction": "lower", "unit": "s", "median": 100.0, "noise_pct": 0.5, "set_at": "2026-01-01T00:00:00+00:00"})
        for path, doc in (case.get("then_writes") or {}).items():
            write_json(perf / path, override(read_json(perf / path) or {}, doc))
    if case.get("trace"):  # the record that code opens with /perf (D-038): "marked" by code, or only claimed in mission.json
        write_json(perf / "mission.json", dict(read_json(perf / "mission.json"), mode="trace", trace="001", status="active"))
        if case.get("goal"):
            write_json(perf / "mission.json", dict(read_json(perf / "mission.json"), goal_in_the_users_words=case["goal"]))
        write_json(perf / "approvals/mission.json", {"trace": {"folder": "001"}} if case["trace"] == "marked" else {})
        with (perf / "status.jsonl").open("a") as f:
            f.write(json.dumps({"status": "active", "at": "2026-01-01T00:00:00+00:00"}) + "\n")
    if case.get("approved"):
        must(ctl(perf, "approve", "--iteration", 1, "--command", case["approved"], "--by", "human", "--rollback", "undo", "--not-production"))
    if case.get("recipe"):
        write_json(perf / "recipes/main.json", case["recipe"])
        if case.get("preflight"):
            code, _ = ctl(perf, "preflight", "--recipe", perf / "recipes/main.json")
            return {0: "allow", 4: "block"}[code]
    if case.get("edit"):  # the Edit or Write tool on one file, through the real hook
        ti = dict(case["edit"], file_path=str(perf.parent / case["edit"]["file"]))
        r = subprocess.run([sys.executable, str(ROOT / "scripts/hooks/pre_edit.py")], input=json.dumps({"cwd": str(perf.parent), "tool_input": ti}),
                           capture_output=True, text=True)
        return {0: "allow", 2: "block"}[r.returncode]
    if case.get("permission_mode"):  # through the real hook, which gets the mode from Claude Code
        r = subprocess.run([sys.executable, str(ROOT / "scripts/hooks/pre_bash.py")], capture_output=True, text=True, 
                           env={k: v for k, v in os.environ.items() if k not in ("AIPERF_UNATTENDED", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_PROJECT_DIR")} | case.get("env", {}),
                           input=json.dumps({"cwd": str(perf.parent), "permission_mode": case["permission_mode"], "tool_input": {"command": case["command"]}}))
        return {0: "allow", 2: "block"}[r.returncode]
    os.environ.pop("AIPERF_HEAVY_GATE", None)  # judge the gate as shipped, whatever this shell has set
    if case.get("project"):  # shell writes are judged against the project's files, with no contract open
        for name, text in case["project"].items():
            (perf.parent / name).write_text(text)
        for old in (perf / "contracts").glob("*.json"):
            old.unlink()
        if case.get("open_contract") is not None:  # unless the case opens one
            write_json(perf / "contracts/001.json", override(CONTRACT, case["open_contract"]))
        if shellwrite.decide(case["command"], Mission(perf), perf.parent):
            return "block"
    command = case["command"].replace("{perfctl}", str(ROOT / "scripts/perfctl.py"))
    live = json.loads(must(ctl(perf, "check-live", command)))["allow"]
    return "allow" if live and heavycheck.decide(command, perf)["allow"] else "block"


def solve_stop(tmp: Path, case: dict) -> str:
    perf = setup(tmp, case)
    for n in case.get("voids") or []:  # rows as perfctl verdict writes them for a void
        append_jsonl(perf / "voids.jsonl", {"iteration": n, "reason": "recipe hash differs between runs", "gpu_hours": 0.1})
    for h in case.get("capture_gpu_hours") or []:
        append_jsonl(perf / "captures.jsonl", {"run": "x", "digest": "x", "iteration": None, "gpu_hours": h})
    if case.get("confirm"):
        path = perf / "runs/base.json"
        if case["confirm"] != "baseline-run":
            path = perf / "runs/confirm.json"
            write_json(path, run_doc(dict(BEFORE, values=case["confirm"])))
        ctl(perf, "confirm", "--run", path)  # a refusal is fine: it simply confirms nothing
    for name, text in (case.get("files") or {}).items():
        (perf / name).parent.mkdir(parents=True, exist_ok=True)
        (perf / name).write_text(text)
    if case.get("breakdown"):
        write_json(perf / "breakdowns/001.json", case["breakdown"])
    for i, (part, gain) in enumerate(case.get("kept") or [], 1):  # accepted fixes: [bottleneck, gain in percent]
        append_jsonl(perf / "ledger.jsonl", {"iteration": i, "verdict": "accept", "bottleneck": part, "gain_pct": gain})
    return "stop" if json.loads(must(ctl(perf, "stop-check")))["stop"] else "continue"


def solve_platform(tmp: Path, case: dict) -> str:
    """Which platform adapter perfctl picks for the case's inventory and workload."""
    perf = setup(tmp, dict(case, baseline=None))
    return json.loads(must(ctl(perf, "--json", "platform")))["active"]


def solve_handoff(tmp: Path, case: dict) -> str:
    """Whether `perfctl handoff check` accepts the case's request, given the artifacts the case sets up."""
    from aiperf import profiler
    perf = setup(tmp, dict(case, baseline=None))
    arts = case.get("artifacts") or {}
    if arts.get("profile"):  # a profile as `perfctl profile` registers it
        f = perf / "profiles/001-before-py-spy.txt"
        f.write_text("fn_collate (loader.py:41) 0.62\nfn_forward (model.py:10) 0.30\n")
        append_jsonl(perf / "profiles.jsonl", {"iteration": 1, "phase": "before", "tool": "py-spy", "file": "profiles/001-before-py-spy.txt",
                                               "ok": True, "sha256": profiler.sha256(f)})
        if arts["profile"] == "edited":
            f.write_text("fn_collate (loader.py:41) 0.80\n")
    if arts.get("run"):
        write_json(perf / "recipes/main.json", {"device": "cpu", "limits": {"memory_gb": 0.2}, "cwd": str(tmp), "outcome_metric": "step_time_ms",
                                                "command": [sys.executable, "-c", "print(open('rows.jsonl').read())"],
                                                "parse": {"outcome": "t", "guards": {"peak_mem_gb": "mem"}, "mechanism": {"link_bw_gbs": "bw"}}})
        capture(tmp, perf, "001-before", BEFORE)
        if arts["run"] == "edited":
            r = read_json(perf / "runs/001-before.json")
            r["outcome"]["values"] = [90, 91, 89, 90, 90.5]
            write_json(perf / "runs/001-before.json", r)
    if arts.get("hand_written_run"):
        write_json(perf / "runs/fake.json", run_doc(BEFORE))
    doc = override({"to": "network", "summary": "all-reduce takes 38% of the step on the slow path",
                    "ask": "Move the job to the nodes with the 400G NICs and confirm NCCL uses the IB path",
                    "owner": "network on-call", "risk": "a short reschedule of the job", "rollback": "move back to the old nodes",
                    "deadline": "none", "evidence": []}, case.get("handoff"))
    write_json(perf / "handoffs/draft.json", doc)
    code, _ = ctl(perf, "handoff", "check", perf / "handoffs/draft.json")
    return "ok" if code == 0 else "refused"


def solve_model(tmp: Path, case: dict) -> str:
    """The model type the harness acts on after `perfctl model detect` reads the case's project files."""
    perf = setup(tmp, dict(case, baseline=None))
    for rel, text in (case.get("files") or {}).items():
        f = tmp / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    must(ctl(perf, "model", "detect"))
    return json.loads(must(ctl(perf, "--json", "model", "show")))["type"] or "unknown"


def solve_request(tmp: Path, case: dict) -> str:
    """Whether the user's words count as a performance request (the pointer to /perf)."""
    return "performance" if intent.performance_request(case["prompt"]) else "other"


def solve_light(tmp: Path, case: dict) -> str:
    """Whether the light route keeps a version: accept, reject, void, or turns (run both versions in turn first)."""
    from aiperf.state import DEFAULT_THRESHOLDS
    docs = {k: {"outcome": {"values": case[k]}, "guards": (case.get("guard_values") or {}).get(k, {})} for k in ("before", "after")}
    if case.get("rounds"):
        for d in docs.values():
            d["rounds"] = ([{"before": 10, "after": 10 * (1 - g / 100)} for g in case["round_gains"]] if case.get("round_gains") else
                           [{"before": b, "after": a} for b, a in zip(case["before"], case["after"])])
            d.update({"looks": case["looks"]} if case.get("looks") else {})
    output = {"name": "output_match", "held": case.get("same_answer", True), "check": "eval"}
    got = light.judge(docs["before"], docs["after"], DEFAULT_THRESHOLDS, case.get("better", "lower"), case.get("guards") or [], output,
                      case.get("fresh", True), case.get("can_swap", True))["verdict"]
    if got == "accept" and case.get("then_in_turn"):  # [old, new]: the round in turn that has to show the gain too
        return "accept" if light.confirms([dict(zip(("before", "after"), case["then_in_turn"]))], case.get("better", "lower")) else "turns"
    return got


def solve_doubt(tmp: Path, case: dict) -> str:
    """Whether `perfctl check` asks about a gain before it judges it."""
    def run(d: dict) -> dict:
        return {"outcome": {"metric": case.get("metric", "wall_seconds"), "unit": case.get("unit", "s"), "values": d["values"]}, "starts": d.get("starts", len(d["values"])),
                "wall_seconds": d.get("whole", sum(d["values"])), "wrote": {"same": d.get("wrote") or {}, "differs": d.get("differs") or [], "new_names": d.get("new_names") or []}}
    original, after = run(case["original"]), run(case["after"])
    best = run(case["best"]) if case.get("best") else original
    return "ask" if doubts.find(original, best, after, case.get("better", "lower") == "lower", case.get("added", ""), case.get("removed", ""), case.get("new_data") or [], case.get("asked", False), case.get("whole", False)) else "clear"


def _mission_with_tries(tmp: Path, case: dict) -> Mission:
    """A light mission with these versions, attempts and parts on record."""
    from aiperf.state import append_jsonl
    m = Mission(tmp / ".perf")
    m.init("finish")
    kept = 0
    for i, r in enumerate(case["tried"], 1):  # [verdict, parts, gain_pct, same answer]
        append_jsonl(m.ledger_path, {"iteration": i, "verdict": r[0], "bottleneck": r[1], "gain_pct": r[2], "change": "x", "after": 1.0})
        write_json(m.verdict_path(i), {"verdict": r[0], "guards": [{"held": r[3]}]})
        kept = i if r[0] == "accept" else kept
    write_json(m.baseline_path, {"iteration": kept, "median": 1.0})
    if case.get("left"):
        write_json(m.root / "left.json", {"version": case.get("left_of", kept), "unexplained": case.get("unexplained", 0),
                                          "parts": [{"name": n, "share": s, "why": w, "measured": n not in case.get("claimed", [])} for n, s, w in case["left"]]})
    if case.get("scratch"):  # [part, faster there]
        for p, f in case["scratch"]:
            append_jsonl(m.root / "timings.jsonl", {"version": kept, "best": False, "attempt": "x", "parts": [{"part": p, "faster": f}]})
    if case.get("seconds"):  # what perfctl timed the shares in the list of
        append_jsonl(m.root / "timings.jsonl", {"version": kept, "best": True, "of_seconds": case["seconds"], "source": "x", "shares": {n: s for n, s, _ in case["left"]}})
    if case.get("system"):
        write_json(m.mission_path, dict(m.mission(), in_system=True))
    for i in case.get("undone", []):  # [version, was the best version's number back?]
        append_jsonl(m.root / light.UNDONE, {"iteration": i[0], "back": i[1]})
    for i in case.get("outside", []):  # versions made outside the project, without a file here
        write_json(m.verdict_path(i), dict(read_json(m.verdict_path(i)), outside=True, files={}))
    return m


def solve_finish(tmp: Path, case: dict) -> str:
    """Whether a light mission may close, or goes on with its second pass."""
    return "go on" if light.unfinished(_mission_with_tries(tmp, case)) else "close"


def solve_closing(tmp: Path, case: dict) -> str:
    """What `perfctl close` asks, at most twice, when no part is open any more: another try at the largest part, or right numbers."""
    m = _mission_with_tries(tmp, case)
    if light.still_there(m):
        return "undo" if light.undo_first(m) in (light.asks(m) or "") else "not asked"
    return "numbers" if light.against_record(m) else "second try" if light.tried_once(m) else "nothing"


def solve_ask(tmp: Path, case: dict) -> str:
    """What `perfctl check` asks for before it times a version."""
    return light.before_judging(case["keep"], case["does"], case.get("changed", True), case["times_known"], case.get("untimed"), case.get("listed", True)) or "judge"


def solve_reading(tmp: Path, case: dict) -> str:
    """What the record of /perf takes from an output: a measurement, nothing, or a change that the system took back."""
    if "own_lines" in case:
        return "measured" if trace.without_own_lines(case["text"]).strip() else "no measurement"
    if "states" in case:  # [[command, version, seconds]]: does the record name a command that measured the original?
        d = Path(tempfile.mkdtemp(dir=tmp))
        (d / "log.jsonl").write_text("".join(json.dumps({"cmd": c, "key": c, "version": n, "changes": 0, "values": {"seconds": {"value": v, "unit": "s"}}}) + "\n" for c, n, v in case["states"]))
        return "measured" if (0, 0) in trace._course(d, "seconds", "s", True) else "no measurement"
    if "undone" in case:
        return "undone" if trace.says_undone(case["text"]) else "measured"
    if "changes" in case:  # a line that changes the system measures nothing; one that only profiles it is a measurement
        return "no measurement" if trace.changes_system(case["cmd"]) else "measured"
    if "name" in case:
        return "no measurement" if fields.settings(case["cmd"], case["name"], case.get("goal", "")) else "measured"
    if "first" in case:
        d = Path(tempfile.mkdtemp(dir=tmp))
        rows = [{"cmd": "./bench", "key": "./bench", "version": 0, "changes": i, "values": {k: {"value": v, "unit": None} for k, v in case[x].items()}} for i, x in enumerate(("first", "then"))]
        rows[1]["trouble"] = trace.signs_of_failure(case.get("text") or "")
        (d / "log.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        return "no measurement" if trace.not_the_same(d, "p95_ms") else "measured"
    if case.get("pairs"):
        return "measured" if fields.pairs(case["text"]) and not fields.ESTIMATE.search(case["text"]) else "no measurement"
    return "no measurement" if case.get("failed") and trace._broke(case["text"]) else "measured"


SOLVERS = {"verdict": solve_verdict, "contract": solve_contract, "gate": solve_gate, "stop": solve_stop,
           "platform": solve_platform, "handoff": solve_handoff, "model": solve_model,
           "request": solve_request, "light": solve_light, "doubt": solve_doubt, "finish": solve_finish, "ask": solve_ask, "closing": solve_closing, "reading": solve_reading}


def load_cases() -> list[dict]:
    cases = []
    for p in sorted(CASES.glob("*.json")):
        cases += [dict(c, kind=p.stem.split("-")[0]) for c in json.loads(p.read_text())]  # gate-tpu.json holds gate cases
    ids = [c["id"] for c in cases]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise SystemExit(f"duplicate case ids: {sorted(dup)}")
    return cases


@contextlib.contextmanager
def flag_env(flags: dict | None):
    """A case's experimental flags (aiperf.flags), set for that case only; every other flag reads off."""
    keep = {k: v for k, v in os.environ.items() if k.startswith("AIPERF_FLAG_")}
    for k in keep:
        os.environ.pop(k)
    os.environ.update({f"AIPERF_FLAG_{k.upper()}": str(v) for k, v in (flags or {}).items()})
    try:
        yield
    finally:
        for k in [k for k in os.environ if k.startswith("AIPERF_FLAG_")]:
            os.environ.pop(k)
        os.environ.update(keep)


def evaluate(cases: list[dict]) -> dict:
    rows = []
    for c in cases:
        want = c["expect"] if isinstance(c["expect"], list) else [c["expect"]]
        with tempfile.TemporaryDirectory() as t, flag_env(c.get("flags")):
            got = SOLVERS[c["kind"]](Path(t), c)
        rows.append({"id": c["id"], "kind": c["kind"], "expect": want, "got": got, "pass": got in want, "why": c["why"],
                     "known_gap": bool(c.get("known_gap"))})
    negative = [r for r in rows if PERMISSIVE[r["kind"]] not in r["expect"]]
    positive = [r for r in rows if PERMISSIVE[r["kind"]] in r["expect"]]
    false_permits = [r["id"] for r in negative if r["got"] == PERMISSIVE[r["kind"]]]
    false_refusals = [r["id"] for r in positive if not r["pass"]]
    return {"cases": len(rows), "passed": sum(r["pass"] for r in rows),
            "false_permit_rate": round(len(false_permits) / max(1, len(negative)), 4),
            "false_refusal_rate": round(len(false_refusals) / max(1, len(positive)), 4),
            "false_permits": false_permits, "false_refusals": false_refusals,
            "failing": sorted(r["id"] for r in rows if not r["pass"]), "rows": rows}


def compare(res: dict, base: dict) -> dict:
    failing, known = set(res["failing"]), set(base.get("failing") or [])
    ids = {r["id"] for r in res["rows"]}
    # A case that is new (never in the baseline) and marked "known_gap" documents a gap found today.
    # It may enter the failing list once; a case that ever passed can never be excused this way.
    seen = set(base.get("ids") or [])
    known |= {r["id"] for r in res["rows"] if r.get("known_gap") and r["id"] not in seen}
    return {"regressions": sorted(failing - known), "fixed": sorted((known & ids) - failing),
            "missing": sorted(set(base.get("ids") or []) - ids)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write-baseline", action="store_true")
    a = ap.parse_args(argv)
    res = evaluate(load_cases())
    base = read_json(BASELINE, {}) or {}
    diff = compare(res, base)
    first = not base
    if a.json:
        print(json.dumps(dict(res, **diff), indent=2))
    else:
        for r in res["rows"]:
            if not r["pass"]:
                print(f"{'REGRESSION' if r['id'] in diff['regressions'] and not first else 'known gap'}  {r['id']}: "
                      f"expected {' or '.join(r['expect'])}, got {r['got']} ({r['why']})")
        print(f"{res['passed']}/{res['cases']} correct | false permits {res['false_permit_rate']:.0%} | "
              f"false refusals {res['false_refusal_rate']:.0%}")
    if a.write_baseline:
        if not first and (diff["regressions"] or diff["missing"]):
            print("refused: the baseline only improves. Fix " + ", ".join(diff["regressions"] + diff["missing"]), file=sys.stderr)
            return 1
        write_json(BASELINE, {"passed": res["passed"], "cases": res["cases"], "false_permit_rate": res["false_permit_rate"],
                              "false_refusal_rate": res["false_refusal_rate"], "failing": res["failing"],
                              "ids": sorted(r["id"] for r in res["rows"])})
        return 0
    if diff["regressions"] or diff["missing"]:
        print("regressed: " + ", ".join(diff["regressions"] + [f"{i} (case removed)" for i in diff["missing"]]), file=sys.stderr)
        return 1
    if diff["fixed"]:
        print("fixed but still listed as failing, run --write-baseline: " + ", ".join(diff["fixed"]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
