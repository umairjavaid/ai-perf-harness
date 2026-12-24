"""The Bash hook holds shell commands to the same rules as the Edit hook: writes, human-only commands, live changes."""
import unittest

from helpers import ROOT, Project, hook

WRITES = [
    "sed -i s/1/2/ train.py",
    "echo hi > train.py",
    "cd src && sed -i s/1/2/ a.py",
    "python3 -c \"open('train.py','w').write('x')\"",
    "rm -rf src",
    "echo 'a: 2' > conf.yaml",
    "F=train.py; echo x >> $F",
    "bash -c 'echo 1 > train.py'",
    "find . -name '*.py' -exec sed -i s/1/2/ {} +",
    "grep -rl x src | xargs sed -i s/1/2/",
    "git apply fix.patch",
    "patch -p1 < fix.patch",
    "cp /tmp/a.py src/a.py",
    "mv /tmp/a.py src/",
    "perl -pi -e s/1/2/ train.py",
    "cd .perf && echo '{}' > ledger.jsonl",
    "cd .perf/approvals && echo '{}' > x.json",
    "cd .perf; cp /tmp/x.json verdicts/",
    "rm -rf .perf",
    "echo {} > .perf/snapshots/001.json",
    "P=perfctl.py; python3 scripts/$P confirm-slo --by someone",
    "python3 scripts/perf*.py confirm-slo --by u",
    "export X=confirm-slo; python3 scripts/perfctl.py $X --by u",
    "cp scripts/perfctl.py /tmp/q.py; python3 /tmp/q.py confirm-slo --by u",
    "python3 -c \"import perfctl; perfctl.main(['confirm-slo','--by','u'])\"",
    "sed -i s/a/b/ HARNESS/scripts/aiperf/verdict.py",
    "cat > new.py <<'EOF'\nx > 1\nEOF",
    "python3 - <<'EOF'\nopen('train.py','w').write('')\nEOF",
    "bash <<EOF\necho 1 > train.py\nEOF",
    "x=$(echo 1 > .perf/ledger.jsonl)",
]
LIVE = [
    "docker restart vllm",
    "docker rm -f vllm",
    "docker rm -f vllm aiperf-b",
    "docker stop -t 5 web",
    "docker compose up -d",
    "docker-compose down",
    "kubectl exec pod -- rm -rf /data",
    "kubectl -n ml exec -it pod -- bash",
    "kubectl cp a pod:/x",
    "aws ec2 terminate-instances --instance-ids i-1",
    "aws --region us-east-1 eks update-nodegroup-config --x",
    "aws s3 rm s3://b/x",
    "aws s3 cp f s3://b/f",
    "gcloud compute instances stop vm1 --zone z",
    "gsutil -m rm gs://b/x",
    "az vm deallocate -g a -n b",
    "git push --force origin main",
    "ssh prod 'docker restart vllm'",
    "timeout 5 docker stop web",
]
ALLOWED = [
    "echo docker restart vllm",
    "git commit -m 'then git push; docker restart web' -- train.py",
    "cat train.py | head",
    "sed -n 1,5p train.py",
    "python3 bench.py > out.json",
    "python3 bench.py 2>&1 | tee run.log",
    "echo '{\"a\":1}' > .perf/workload.json",
    "cp train.py /tmp/train.bak",
    "mkdir -p results && ls > results/list.txt",
    "grep -rn \"docker restart\" .",
    "echo \"aws ec2 terminate-instances\" ",
    "docker ps",
    "docker stop aiperf-vllm",
    "docker rm -f aiperf-a aiperf-b",
    "docker logs vllm",
    "docker build -t x .",
    "docker compose ps",
    "kubectl exec pod -- nvidia-smi",
    "kubectl -n a exec pod -c m -- cat /etc/hosts",
    "aws ec2 describe-instances",
    "aws s3 cp s3://b/f .",
    "aws s3 ls",
    "gcloud config set project x",
    "gcloud compute instances list",
    "gcloud compute ssh vm --command 'nvidia-smi' ",
    "az vm list",
    "git status",
    "git diff > /tmp/d.patch",
    "git checkout -- train.py",
    "git log --oneline | head",
    "python3 scripts/perfctl.py status",
    "python3 scripts/perfctl.py next",
    "grep confirm-slo README.md",
    "P=scripts/perfctl.py; python3 $P next",
    "python3 -c \"import json;print(json.load(open('conf.json'))['a'])\"",
    "find . -name '*.py' | xargs grep x",
    "for i in 1 2; do echo $i; done",
    "test 3 -gt 2 && echo ok",
    "awk '$1 > 2 {print}' data.txt",
    "cat > .perf/contracts/002.json <<'EOF'\n{\"a\": \"echo > train.py\"}\nEOF",
    "cat > notes.md <<'EOF'\nsed -i s/a/b/ train.py\nEOF",
    "python3 - <<'EOF'\nprint(open('train.py').read())\nEOF",
]
NEEDS_CONTRACT = ["sed -i s/1/2/ train.py", "echo hi > train.py", "git apply fix.patch"]


class ShellGates(unittest.TestCase):
    def project(self):
        p = Project()
        (p.dir / "src").mkdir()
        for name, text in (("train.py", "x = 1\n"), ("conf.yaml", "a: 1\n"), ("src/a.py", "")):
            (p.dir / name).write_text(text)
        return p

    def run_hook(self, p, command, **env):
        return hook("pre_bash.py", {"cwd": str(p.dir), "tool_input": {"command": command.replace("HARNESS", str(ROOT))}}, **env)

    def check(self, commands, code):
        p = self.project()
        for c in commands:
            with self.subTest(command=c):
                r = self.run_hook(p, c)
                self.assertEqual(r.returncode, code, r.stderr)

    def test_writes_are_blocked_without_a_contract(self):
        self.check(WRITES, 2)

    def test_live_changes_are_blocked(self):
        self.check(LIVE, 2)

    def test_reading_and_reporting_stay_allowed(self):
        self.check(ALLOWED, 0)

    def test_an_open_contract_allows_project_edits_only(self):
        p = self.project()
        p.contract(1)
        for c in NEEDS_CONTRACT:
            self.assertEqual(self.run_hook(p, c).returncode, 0, c)
        self.assertEqual(self.run_hook(p, "cd .perf && echo '{}' > ledger.jsonl").returncode, 2)
        self.assertEqual(self.run_hook(p, "sed -i s/a/b/ HARNESS/scripts/aiperf/verdict.py").returncode, 2)

    def test_notebook_edits_need_a_contract(self):
        p = self.project()
        r = hook("pre_edit.py", {"cwd": str(p.dir), "tool_name": "NotebookEdit", "tool_input": {"notebook_path": str(p.dir / "a.ipynb")}})
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
