import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PERFCTL = ROOT / "scripts" / "perfctl.py"
HOOKS = ROOT / "scripts" / "hooks"

# The lock on the machine's timing is for real runs. Test processes run side by side and measure nothing real, so each has its own.
_LOCKS = tempfile.TemporaryDirectory()
os.environ.setdefault("AIPERF_LOCK_DIR", _LOCKS.name)


def machine_path(folder: Path, pci=(), nvidia=None, *, on_battery=False) -> str:
    """The hook subprocesses see the test's hardware or its own bin/nvidia-smi, not the host's GPU and battery."""
    folder.mkdir(exist_ok=True)
    # Do not import the harness into the timed Python programs themselves.
    (folder / "sitecustomize.py").write_text(f"""import sys
if sys.argv[0].startswith({str(ROOT / 'scripts') + os.sep!r}):
    from pathlib import Path
    sys.path.insert(0, {str(ROOT / 'scripts')!r})
    from aiperf import gpuprofile, hwprobe
    sys.path.pop(0)
    hwprobe.pci_accelerators = lambda: {list(pci)!r}
    hwprobe.power_info = lambda: {{"on_battery": {on_battery!r}}}
    if not Path({str(folder.parent / 'bin/nvidia-smi')!r}).is_file():
        hwprobe.nvidia_info = lambda run=None: {nvidia or {"usable": False, "gpus": []}!r}
        hwprobe.gpu_memory = lambda run=None: []
        gpuprofile.has_gpu = lambda: hwprobe.nvidia_info()["usable"]
""")
    return str(folder)


def perfctl(perf_dir, *args, check=True):
    r = subprocess.run([sys.executable, str(PERFCTL), "--perf-dir", str(perf_dir), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"perfctl {args} failed ({r.returncode}): {r.stdout}\n{r.stderr}")
    return r


def hook(name, payload, env=None):
    e = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_SESSION_ATTENDED", "AIPERF_UNATTENDED")}  # the tests may run in a session too
    e.update(env or {})
    return subprocess.run([sys.executable, str(HOOKS / name)], input=json.dumps(payload), capture_output=True, text=True, env=e)


def write_as_perfctl(path, obj):
    """Write a protected file the way perfctl does (integrity-tracked), for fixtures that stand in for a perfctl step."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from aiperf.state import write_json
    write_json(Path(path), obj)
    return Path(path)


def end_mission(perf, status="done"):
    """End a mission the way `perfctl close` does, for tests that need a finished one."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from aiperf.state import Mission
    m = Mission(Path(perf))
    m.set_status(m.raw(), status)


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2))
    return path


class Project:
    """A temp project with an initialized, confirmed mission."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.perf = self.dir / ".perf"
        perfctl(self.perf, "init", "--title", "test", "--mode", "full")
        m = json.loads((self.perf / "mission.json").read_text())
        m.update(status="active")
        m["slo"] = {"outcome_metric": "step_time_ms", "direction": "lower", "target": 80.0, "unit": "ms"}
        m["budget"] = {"max_iterations": 10, "max_gpu_hours": None, "deadline": None}
        m["thresholds"]["required_delegations"] = []
        self.put_mission(m)
        write(self.perf / "workload.json", {"hardware": "8xH100", "driver": "560", "cuda": "12.6", "gpus": 8, "nodes": 2})
        perfctl(self.perf, "inventory", check=False)

    def set_driver(self, version):
        """Simulate a driver reported by inventory, independent of the workload description."""
        path = self.perf / "inventory/hardware.json"
        hw = json.loads(path.read_text())
        hw["nvidia"] = {"usable": True, "driver_cuda": "12.6", "gpus": [{"name": "H100", "driver_version": version}]}
        hw["accelerator"] = {"status": "usable", "kind": "nvidia", "count": 1, "summary": "H100"}
        write_as_perfctl(path, hw)

    def put_mission(self, m, confirm=True, waive=True):
        """Write mission.json and, as the human would, confirm it."""
        path = write(self.perf / "mission.json", m)
        if confirm:
            perfctl(self.perf, "confirm-slo", "--by", "test", *(["--no-answer-check", "test: made-up runs"] if waive else []))
        return path

    def run(self, name, values, mech=None, guards=None, recipe="r1", gpu_hours=0.5):
        return write(self.perf / "runs" / f"{name}.json", {
            "recipe_hash": recipe, "outcome": {"metric": "step_time_ms", "values": values},
            "mechanism": mech or {}, "guards": guards or {}, "gpu_hours": gpu_hours})

    def contract(self, n, key="nccl.algo=tree", bottleneck="allreduce", reverts=None, recipe="r1"):
        bd = self.perf / "breakdowns" / f"{n:03d}.json"
        measured = next((i["share"] for i in (json.loads(bd.read_text()).get("items") or []) if i.get("name") == bottleneck), 0.38) if bd.exists() else 0.38
        c = {
            "iteration": n, "owner_agent": "collectives-network",
            "bottleneck": {"name": bottleneck, "regime": "communication_bound", "share": measured},  # the share the profile measured
            "hypothesis": "traffic crosses nodes on the slow path",
            "change": {"key": key, "summary": f"set {key}", "reverts": reverts or []},
            "outcome_metric": {"name": "step_time_ms", "direction": "lower", "unit": "ms"},
            "mechanism_metric": {"name": "link_bw_gbs", "direction": "increase", "predicted_after": 90},
            "predicted_effect": {"outcome_gain_pct_low": 15, "outcome_gain_pct_high": 25},
            "guards": [{"name": "peak_mem_gb", "kind": "max", "limit": 75}],
            "recipe": {"hash": recipe, "trials": 5, "warmup": 3},
            "acceptance_bar": {"noise_multiple": 2},
            "rollback": "restore last-known-good env",
        }
        self.profile(n, bottleneck)
        return write(self.perf / "contracts" / f"{n:03d}.json", c)

    def profile(self, n, bottleneck="allreduce", share=0.38):
        """A measured breakdown for iteration n, as a profile would leave it (perfctl requires one before a verdict)."""
        bd = self.perf / "breakdowns" / f"{n:03d}.json"
        if bd.exists():
            return bd
        ev = self.perf / "profiles" / f"{n:03d}.nsys-rep.txt"
        ev.parent.mkdir(parents=True, exist_ok=True)
        ev.write_text("fixture profile\n")
        return write(bd, {"iteration": n, "attributed_share": 0.9, "items": [
            {"name": bottleneck, "regime": "communication_bound", "share": share, "source_tool": "nsys",
             "evidence_file": f"profiles/{n:03d}.nsys-rep.txt"},
            {"name": "compute", "regime": "compute_bound", "share": round(min(0.9 - share, share * 0.8), 2), "source_tool": "nsys",
             "evidence_file": f"profiles/{n:03d}.nsys-rep.txt"}]})

    def cleanup(self):
        self.tmp.cleanup()
