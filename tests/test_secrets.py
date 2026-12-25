"""Passwords and keys stay out of the files the harness writes and out of the jobs it starts. All secrets here are made up."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import PERFCTL, Project, ROOT, hook, write

sys.path.insert(0, str(ROOT / "scripts"))

from aiperf import integrity, jobenv, redact  # noqa: E402

FAKE = {"HF_TOKEN": "hf_" + "FAKEfake0123456789FAKEfake01234567", "ANTHROPIC_API_KEY": "sk-" + "ant-api03-FAKE0123456789abcdef_0123456789-xyz", "DB_PASSWORD": "correct-horse-battery-9",
        "AWS_SECRET_ACCESS_KEY": "wJalrFAKEKEY/0123456789", "GH_TOKEN": "ghp_" + "FAKE0123456789abcdef0123456789abcdef", "DATABASE_URL": "postgres://me:pw-in-url-77@db/x"}
SHOW = "import json,os; print(json.dumps({'seconds': 1.0})); json.dump(dict(os.environ), open('env.json','w')); print(os.environ.get('HF_TOKEN'))"


class RedactTest(unittest.TestCase):
    def test_certain_secrets_go_and_ordinary_text_stays(self):
        for v in (FAKE["HF_TOKEN"], FAKE["GH_TOKEN"], FAKE["ANTHROPIC_API_KEY"], "AKIAFAKEFAKE12345678", "sk-" + "0123456789abcdef" * 2, "npm_" + "aB3" * 12,
                  "glpat-" + "FAKE0123456789abcdef", "xoxb-" + "123456789012-FAKEfake0123", "nvapi-" + "f4K-e0_Fa7kE" * 5, "glpat-" + "FaKe-NoDiGiTs_FaKeKe", "gsk_" + "FAKE0123fake" * 4,
                  "eyJ" + "hbGciOiJIUzI1NiJ9.eyJ" + "zdWIiOiJmYWtlIn0." + "FAKE0123fake" * 3, "-----BEGIN RSA PRIVATE KEY-----\nabc\n"):
            self.assertNotIn(v, redact.clean(f"x {v} y"))
        self.assertEqual(redact.clean("postgres://me:pw@db/x"), "postgres://me:[removed]@db/x")
        for t in ("max_tokens=128", "task-queue sk-learn", "use a token bucket", "http://localhost:8000/v1", "Bearer of news", "a" * 64):
            self.assertEqual(redact.clean(t), t)

    def test_names_that_begin_like_a_key_stay(self):
        for t in ("python3 hf_generate_benchmark.py", "hf_quantization_config", "sk-learn-pipeline", "sk-learn-pipeline-with-a-very-long-name-v2", "npm_install_all_packages",
                  "/srv/hf_inference_server/app.py", "pypi-mirror-server-config", "Bearer authentication-required", "glpat-documentation-page", "nvapi-client-for-the-model-catalogue-and-its-tests",
                  "sk-FlashAttention2-Llama-3-8B-Instruct-int8-results-2026.json",
                  "nvapi-Kernel-FlashAttention2-benchmark-v2-results-2026-12", "gsk_benchmark_results_for_all_models_2026_12", "eyJ.py"):
            self.assertEqual(redact.clean(t), t)

    def test_a_file_keeps_its_name_whatever_it_holds(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"DB_PASSWORD": "inference-app"}):
            redact._known.cache_clear()
            self.addCleanup(redact._known.cache_clear)
            f = Path(d) / "inference-app.py"
            f.touch()
            self.assertEqual(redact.deep({"files": [str(f)], "note": "login inference-app"}), {"files": [str(f)], "note": "login [removed]"})

    def test_names(self):
        for n in ("HF_TOKEN", "OPENAI_API_KEY", "DB_PASSWORD", "AWS_SECRET_ACCESS_KEY", "WANDB_API_KEY", "GITHUB_TOKEN"):
            self.assertTrue(redact.is_secret(n), n)
        for n in ("TOKENIZERS_PARALLELISM", "MAX_TOKENS", "HF_HOME", "CUDA_VISIBLE_DEVICES", "KEYBOARD"):
            self.assertFalse(redact.is_secret(n), n)


class JobEnvTest(unittest.TestCase):
    def test_the_allow_list_keeps_what_the_stack_needs(self):
        keep = {"CUDA_VISIBLE_DEVICES": "0", "NCCL_DEBUG": "INFO", "HF_HOME": "/m", "HF_HUB_OFFLINE": "1", "TOKENIZERS_PARALLELISM": "false", "LD_LIBRARY_PATH": "/l",
                "OMP_NUM_THREADS": "4", "PYTORCH_CUDA_ALLOC_CONF": "x", "HTTPS_PROXY": "http://u:p@proxy", "XDG_RUNTIME_DIR": "/run/u", "MASTER_ADDR": "h",
                "SLURM_JOB_ID": "1", "VLLM_USE_V1": "1", "CLAUDECODE": "1"}
        with mock.patch.dict(os.environ, {**keep, **FAKE, "MY_SETTING": "x", "VLLM_API_KEY": "abc"}):
            env = jobenv.build()
            self.assertEqual({k: env.get(k) for k in keep}, keep)
            self.assertFalse(set(env) & {*FAKE, "MY_SETTING", "VLLM_API_KEY"})
            env = jobenv.build({"pass_env": ["HF_TOKEN", "NOT_SET"], "env": {"A": 1}}, {"B": 2})
            self.assertEqual((env["HF_TOKEN"], env["A"], env["B"]), (FAKE["HF_TOKEN"], "1", "2"))
            self.assertNotIn("NOT_SET", env)


class MissionTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.tmp.cleanup)
        self.recipe = {"device": "cpu", "limits": {"memory_gb": 0.2}, "command": [sys.executable, "-c", SHOW], "cwd": "../..", "outcome_metric": "step_time_ms",
                       "parse": {"outcome": "seconds"}, "outputs": {"file": "env.json"}}

    def ctl(self, *args):
        return subprocess.run([sys.executable, str(PERFCTL), "--perf-dir", str(self.p.perf), *map(str, args)], capture_output=True, text=True,
                              env=dict(os.environ, **FAKE), cwd=self.p.dir)

    def capture(self, **change):
        path = write(self.p.perf / "recipes/main.json", dict(self.recipe, **change))
        return self.ctl("capture", "--recipe", path, "--out", self.p.perf / "runs/x.json")

    def test_nothing_secret_reaches_a_job_or_a_file(self):
        r = self.capture()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(set(json.loads((self.p.dir / "env.json").read_text())) & set(FAKE))
        for tool, cmd in (("escalate", ["--type", "other", "--note", f"login failed with {FAKE['DB_PASSWORD']} and {FAKE['GH_TOKEN']}"]),
                          ("report", [])):
            self.assertEqual(self.ctl(tool, *cmd).returncode, 0)
        env = dict(FAKE)
        hook("pre_bash.py", {"cwd": str(self.p.dir), "tool_input": {"command": f"sudo env X={FAKE['AWS_SECRET_ACCESS_KEY']} curl {FAKE['DATABASE_URL']}"}}, env)
        stored = [f for f in self.p.perf.rglob("*") if f.is_file()]
        self.assertGreater(len(stored), 5)
        for f in stored:
            text = f.read_text(errors="replace")
            for k, v in {**FAKE, "DATABASE_URL": "pw-in-url-77"}.items():
                self.assertNotIn(v, text, (f, k))

    def test_a_recipe_names_a_variable_and_never_holds_its_value(self):
        self.assertEqual(self.capture(pass_env=["HF_TOKEN"], outputs=None).returncode, 0)
        got = json.loads((self.p.dir / "env.json").read_text())
        self.assertEqual(got["HF_TOKEN"], FAKE["HF_TOKEN"])
        self.assertNotIn("DB_PASSWORD", got)
        for bad in ({"env": {"HF_TOKEN": FAKE["HF_TOKEN"]}}, {"env": {"X_PASSWORD": "short"}}, {"command": ["app", "--key", FAKE["ANTHROPIC_API_KEY"]]},
                    {"pass_env": "HF_TOKEN"}):
            r = self.capture(**bad)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertIn("pass_env", r.stderr)

    def test_a_mission_works_in_a_folder_named_like_a_key(self):
        with tempfile.TemporaryDirectory() as d:
            at = Path(d) / "hf_inference_server-sk-learn-pipeline"
            at.mkdir()
            r = subprocess.run([sys.executable, "-m", "unittest", "test_undo_outputs_pairs.Undo"], cwd=ROOT / "tests", env=dict(os.environ, TMPDIR=str(at)),
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])

    def test_a_failure_names_the_variable_that_was_left_out(self):
        r = self.capture(command=[sys.executable, "-c", "import os; os.environ['DATABASE_URL']"], outputs=None)
        self.assertIn("Not given to the job", r.stderr)
        self.assertIn("DATABASE_URL", r.stderr)
        self.assertNotIn("pw-in-url-77", r.stderr)

    def test_the_hooks_refuse_to_store_a_key(self):
        rec = self.p.perf / "recipes/a.json"
        r = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(rec), "content": json.dumps({"env": {"HF_TOKEN": FAKE["HF_TOKEN"]}})}})
        self.assertEqual(r.returncode, 2)
        self.assertIn("pass_env", r.stderr)
        cmd = f"echo '{FAKE['HF_TOKEN']}' > .perf/recipes/a.json"
        self.assertEqual(hook("pre_bash.py", {"cwd": str(self.p.dir), "tool_input": {"command": cmd}}).returncode, 2)

    def test_the_refusal_log_stays_out_of_git_and_a_clone_verifies(self):
        hook("pre_bash.py", {"cwd": str(self.p.dir), "tool_input": {"command": "sudo reboot"}})
        self.assertIn("audit.jsonl", (self.p.perf / ".gitignore").read_text().splitlines())
        with tempfile.TemporaryDirectory() as d:
            clone = Path(d) / ".perf"
            ignored = (self.p.perf / ".gitignore").read_text().split()
            shutil.copytree(self.p.perf, clone, ignore=shutil.ignore_patterns(*[x.rstrip("/") for x in ignored]))
            self.assertFalse((clone / "audit.jsonl").exists())
            self.assertEqual(integrity.verify(clone)["problems"], [])
            self.assertEqual(hook("pre_bash.py", {"cwd": d, "tool_input": {"command": "sudo reboot"}}).returncode, 2)
            self.assertEqual(integrity.verify(clone)["problems"], [])  # it started its own log
        (self.p.perf / "audit.jsonl").unlink()
        self.assertIn("audit.jsonl was removed outside perfctl", integrity.verify(self.p.perf)["problems"])


if __name__ == "__main__":
    unittest.main()
