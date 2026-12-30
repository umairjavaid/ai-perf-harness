"""A GPU is in the machine and cannot be used (D-044): CPU jobs run, GPU jobs stop, and the way out that perfctl prints works when it is printed.

No GPU is needed: every process that these tests start is told what the machine holds, through a sitecustomize module that replaces two probes."""
import contextlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import PERFCTL, ROOT
from test_trace import FAST, SLOW, Base

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import gpuprofile, hwprobe, preflight  # noqa: E402
from aiperf.state import Mission, read_json  # noqa: E402

CARD = {"pci": "0000:01:00.0", "vendor": "NVIDIA", "class": "0x0300", "driver": "nvidia", "numa_node": 0, "boot_vga": False, "link_width": 8, "link_width_max": 8, "device_id": "2820"}
SEEN = {"index": "0", "name": "RTX 4070", "driver_version": "560.1", "memory.total": "8188", "memory.used": "300"}
BLIND = {"usable": False, "gpus": []}
MACHINES = {"broken": ([CARD], BLIND), "nouveau": ([dict(CARD, driver="nouveau")], BLIND), "amd": ([dict(CARD, vendor="AMD", driver="amdgpu")], BLIND),
            "usable": ([CARD], {"usable": True, "gpus": [SEEN]}), "none": ([], BLIND)}
GPU_PROGRAM = "try:\n    import cupy as np\nexcept ImportError:\n    np = None  # goes on, on the CPU\n" + SLOW


class OnAMachine(Base):
    kind = "broken"

    def setUp(self):
        super().setUp()
        self.on(self.kind)
        (self.p / "app.py").write_text(SLOW)

    def on(self, kind):
        d = self.p.parent / f"machine-{kind}"
        d.mkdir(exist_ok=True)
        pci, nvidia = MACHINES[kind]
        (d / "sitecustomize.py").write_text(f"import sys\nsys.path.insert(0, {str(ROOT / 'scripts')!r})\nfrom aiperf import hwprobe\nhwprobe.pci_accelerators = lambda: {pci!r}\n"
                                            f"hwprobe.nvidia_info = lambda run=None: {nvidia!r}\nsys.path.pop(0)\n")
        self.env.update(PYTHONPATH=str(d), AIPERF_LOCK_DIR=str(self.p.parent))

    def perfctl(self, *args, ok=None):
        r = subprocess.run([sys.executable, str(PERFCTL), *args], capture_output=True, text=True, env=self.env, cwd=self.p)
        if ok is not None:
            self.assertEqual(r.returncode == 0, ok, f"{args}\n{r.stdout}\n{r.stderr}")
        return r

    def start(self, *more, ok=None):
        return self.perfctl("start", "make it faster", "--run", "python3 app.py", "--output", "-", "--keep", "adds up every number", *more, ok=ok)

    def printed_way_out(self, r):
        """The command for a person, exactly as perfctl printed it, with the two words that they fill in."""
        text = r.stdout + r.stderr
        self.assertIn("approve-fallback", text)
        line = next(x for x in text.split("`") if "approve-fallback" in x)
        return subprocess.run(shlex.split(line.replace("NAME", "umair").replace("WHY", "driver later")), capture_output=True, text=True, env=self.env, cwd="/")


class StartTest(OnAMachine):
    def test_a_job_that_does_not_say_stops_and_names_both_ways_out(self):
        r = self.start(ok=False)
        self.assertIn("Nobody said whether this program uses the GPU", r.stdout)
        self.assertIn("say so with `--device cpu`", r.stdout)
        self.assertIn("sandbox", r.stdout)
        self.assertFalse(self.m.exists())  # nothing was opened

    def test_a_cpu_job_runs_from_start_to_close(self):
        said = json.loads(self.start("--device", "cpu", ok=True).stdout)
        self.assertIn("nothing in its code names a GPU", said["without_the_gpu"])
        self.assertEqual(self.perfctl("doctor").returncode, 0)
        self.assertEqual(self.perfctl("inventory").returncode, 0)
        self.perfctl("measure", ok=True)
        (self.p / "app.py").write_text(FAST)
        self.perfctl("check", "the sum of a range in C", "--part", "everything", "--less", "none", "--does", "app.py: sum(range(3000000)) still adds up every number of the range",
                     "--untimed", "one loop is the whole program", ok=True)
        self.assertEqual([r["verdict"] for r in self.m.ledger()], ["accept"])
        self.perfctl("close", "--stopped", "what is left is the start of Python", ok=True)
        self.assertIn("**Not measured on a GPU**: NVIDIA driver is bound but nvidia-smi fails", (self.m.root / "reports/report.md").read_text())
        self.perfctl("verify", ok=True)

    def test_a_gpu_program_called_a_cpu_job_stops_until_a_person_decides(self):
        (self.p / "app.py").write_text("import helper\n" + SLOW)
        (self.p / "helper.py").write_text(GPU_PROGRAM)
        r = self.start("--device", "cpu", ok=False)
        self.assertIn("helper.py names `cupy`", r.stdout)
        self.assertFalse(self.m.exists())
        self.assertEqual(self.printed_way_out(r).returncode, 0)
        said = json.loads(self.start("--device", "cpu", ok=True).stdout)
        self.assertIn("approved by umair (driver later)", said["without_the_gpu"])
        self.perfctl("measure", ok=True)
        self.perfctl("verify", ok=True)

    def test_the_printed_way_out_works_before_a_mission_exists(self):
        self.assertEqual(self.printed_way_out(self.start(ok=False)).returncode, 0)
        self.assertEqual(self.perfctl("doctor").returncode, 0)
        self.start(ok=True)
        self.assertEqual(read_json(self.m.root / "recipes/main.json")["device"], "cpu")
        self.perfctl("verify", ok=True)

    def test_a_gpu_job_stops_also_after_a_person_chose_the_cpu(self):
        r = self.start("--device", "gpu", ok=False)
        self.assertIn("a person decides that", r.stdout)
        self.assertEqual(self.printed_way_out(r).returncode, 0)
        self.assertIn("start it again with `--device cpu`", self.perfctl("guard", "--memory-gb", "0.5", "--device", "gpu", "--", "python3", "app.py", ok=False).stderr)

    def test_guard_and_recipes_hold_to_the_same_rule(self):
        self.perfctl("guard", "--memory-gb", "0.5", "--device", "cpu", "--", "python3", "app.py", ok=True)
        (self.p / "fit.py").write_text(GPU_PROGRAM)
        self.assertIn("fit.py names `cupy`", self.perfctl("guard", "--memory-gb", "0.5", "--device", "cpu", "--", "python3", "fit.py", ok=False).stderr)
        self.perfctl("init", "--title", "t", "--mode", "quick", ok=True)
        self.assertEqual(self.perfctl("inventory").returncode, 4)
        out = json.loads(self.perfctl("recipe", "init", "--kind", "train", ok=True).stdout)
        self.assertEqual((out["device"], out["preflight_ok"]), ("cpu", False))  # the inventory chose the CPU, and nobody else did
        self.assertTrue(any("Nobody said" in f for f in out["preflight_failures"]))

    def test_other_accelerators_and_drivers(self):
        for kind, says in (("nouveau", "bound to driver nouveau"), ("amd", "AMD accelerator found")):
            self.on(kind)
            self.assertIn(says, self.start(ok=False).stdout)
            self.perfctl("guard", "--memory-gb", "0.5", "--device", "cpu", "--", "python3", "app.py", ok=True)

    def test_nothing_changes_where_the_gpu_works_or_there_is_none(self):
        for kind, device in (("none", "cpu"), ("usable", "gpu")):
            self.on(kind)
            said = json.loads(self.start(ok=True).stdout)
            recipe = read_json(self.m.root / "recipes/main.json")
            self.assertEqual((recipe["device"], recipe.get("device_from")), (device, "inventory" if device == "gpu" else None))
            self.assertNotIn("without_the_gpu", said)
            self.assertEqual(self.perfctl("doctor").returncode, 0)


class ApprovalTest(OnAMachine):
    """What a person decided holds for one mission: the open one, or the next."""

    def approve(self):
        self.perfctl("approve-fallback", "--to", "cpu", "--by", "umair", "--reason", "driver later", ok=True)

    def done(self):
        self.m.set_status(read_json(self.m.mission_path), "done")

    def test_given_after_a_mission_ended_it_holds_for_the_next_one_only(self):
        self.start("--device", "cpu", ok=True)
        self.done()
        self.start(ok=False)
        self.approve()
        self.start(ok=True)
        self.perfctl("verify", ok=True)
        self.done()
        self.start(ok=False)

    def test_given_during_a_mission_it_ends_with_it(self):
        self.start("--device", "cpu", ok=True)
        self.approve()
        self.done()
        self.start(ok=False)

    def test_only_a_person_can_give_it_also_without_a_mission(self):
        line = f"python3 {PERFCTL} --perf-dir {self.m.root} approve-fallback --to cpu --by umair --reason x"
        for cmd in (line, "mkdir -p .perf/approvals && echo '{}' > .perf/approvals/fallback-cpu.json"):
            self.assertEqual(self.hook("pre_bash", tool_name="Bash", tool_input={"command": cmd}).returncode, 2, cmd)
        self.assertEqual(self.hook("pre_edit", tool_name="Write", tool_input={"file_path": str(self.m.root / "approvals/fallback-cpu.json"), "content": "{}"}).returncode, 2)
        for client, data in (("codex", {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": line}}), ("cursor", {"hook_event_name": "beforeShellExecution", "command": line})):
            r = subprocess.run([sys.executable, str(ROOT / "scripts/clients/pre_client.py"), client], input=json.dumps({"cwd": str(self.p), "session_id": "s", **data}), capture_output=True, text=True, env=self.env, cwd=self.p)
            self.assertIn("human-only", r.stdout + r.stderr, client)


class RecordTest(OnAMachine):
    """/perf: nothing is declared there, and its closing comparison repeats the command that already ran."""

    def test_a_cpu_program_is_compared_when_the_turn_ends(self):
        self.perf("python3 app.py is slow")
        self.assertIn("--device cpu", self.perfctl("measure", "--", "python3", "app.py", ok=False).stderr)
        self.perfctl("measure", "--device", "cpu", "--runs", "2", "--", "python3", "app.py", ok=True)
        self.bash("python3 app.py")
        self.edit("app.py", FAST)
        self.bash("python3 app.py")
        r = self.stop()
        self.assertIn("times better", r.stdout + r.stderr)
        self.assertEqual([v for v, _ in self.verdicts()], ["accept"], r.stdout)
        self.assertIn("its command had run here already, and nothing in its code names a GPU", (self.m.root / "reports/report.md").read_text())

    def test_a_gpu_program_is_not_compared_on_the_cpu_until_a_person_says_so(self):
        self.edit("app.py", GPU_PROGRAM)
        self.perf("python3 app.py is slow")
        self.bash("python3 app.py")
        self.edit("app.py", GPU_PROGRAM.replace(SLOW, FAST))
        self.bash("python3 app.py")
        finish = ("finish", "a sum in C", "--run", "python3 app.py", "--output", "-", "--less", "none")
        r = self.perfctl(*finish, ok=False)
        self.assertIn("app.py names `cupy`", r.stdout + r.stderr)
        self.assertTrue(self.m.tracing())  # the record goes on
        self.assertEqual(self.printed_way_out(r).returncode, 0)
        self.perfctl(*finish, ok=True)
        self.assertIn("approved by umair", (self.m.root / "reports/report.md").read_text())


class SignTest(unittest.TestCase):
    def sign(self, cmd, **files):
        with tempfile.TemporaryDirectory() as t:
            for name, text in files.items():
                p = Path(t) / name.replace("__", "/").replace("_dot_", ".")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(text if isinstance(text, bytes) else text.encode())
            return gpuprofile.sign_of_a_gpu(Path(t), Path(t), cmd)

    def test_what_may_use_a_gpu(self):
        for cmd, files in (("python3 a.py", {"a_dot_py": "import torch\n"}), ("python3 a.py", {"a_dot_py": "from transformers import pipeline\n"}), ("python3 a.py --device gpu", {"a_dot_py": "print(1)"}),
                           ("python3 a.py", {"a_dot_py": "import subprocess\nsubprocess.run(['python3', 'b.py'])\n", "b_dot_py": "import jax\n"}), ("docker run --gpus all img", {}),
                           ("python3 -c 'import torch'", {}), ("python3 a.py", {"a_dot_py": "import json, os as o, torch\n"}), ("python3 a.py", {"a_dot_py": "t = importlib.import_module('jax')\n"}),
                           ("./app data", {"app": b"\x7fELF" + b"\0" * 50 + b"libcudart.so.12"}), ("make bench", {"src__k_dot_cu": "__global__ void f();", "Makefile": "bench:\n\tnvcc src/k.cu\n"}),
                           ("cargo run", {"src__main_dot_rs": "use opencl::Device;"}), ("python3 a.py", {"a_dot_py": "m = XGBClassifier(tree_method='gpu_hist')\n"})):
            self.assertTrue(self.sign(cmd, **files), (cmd, files))

    def test_what_does_not(self):
        for cmd, files in (("python3 a.py", {"a_dot_py": "import json\nprint(1)\n"}), ("python3 a.py", {"a_dot_py": "# no GPU needed\nimport numpy\n", "other_dot_py": "import torch\n"}),
                           ("./app data", {"app": b"\x7fELF" + b"\0" * 50}), ("make bench", {"main_dot_c": "#include <stdio.h>\n", "Makefile": "bench: main\n"})):
            self.assertIsNone(self.sign(cmd, **files), (cmd, files))


if __name__ == "__main__":
    with contextlib.suppress(SystemExit):
        unittest.main()
