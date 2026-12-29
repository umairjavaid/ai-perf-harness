"""Recognize heavy jobs (model servers, training launchers, GPU containers) and require the resource guard.

An unguarded model server on a workstation can exhaust RAM, swap the desktop to a standstill and
force a hard reboot. These commands may run only through `perfctl capture` (which runs preflight
and the guard) or `perfctl guard --memory-gb N --device gpu|cpu -- ...`. Active whenever the aiperf hooks are on;
set AIPERF_HEAVY_GATE=off to disable (for example on a dedicated, headless benchmark node).
"""
from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path

from .livecheck import segments

HEAVY_PATTERNS = [
    (r"\bvllm\b\s+(serve|bench)\b|\bvllm\.entrypoints\b|-m\s+vllm\b", "vLLM server"),
    (r"\bsglang\.launch_server\b|-m\s+sglang\b", "SGLang server"),
    (r"\btrtllm-serve\b|\btrtllm-build\b|\btensorrt_llm\b.*\bserve\b", "TensorRT-LLM"),
    (r"\bllama-server\b|\bllama\.cpp\b.*\bserver\b|\bllama-cli\b", "llama.cpp"),
    (r"\bollama\b\s+(serve|run)\b", "Ollama"),
    (r"\btext-generation-launcher\b|\btgi\b\s+serve", "TGI server"),
    (r"\btritonserver\b", "Triton server"),
    (r"\btorchserve\b\s+(--start|--foreground)|\btorch-model-archiver\b.*--serve", "TorchServe server"),
    (r"\bonnxruntime_server\b|\bonnxruntime\.server\b", "ONNX Runtime server"),
    (r"\bbentoml\b\s+serve\b", "BentoML server"),
    (r"\bmlflow\b\s+models\s+serve\b", "MLflow model server"),
    (r"\btorchrun\b|\btorch\.distributed\.(run|launch)\b|\bdeepspeed\b\s|\baccelerate\b\s+launch\b", "distributed training launcher"),
    (r"\b(docker|podman)\b\s+run\b.*(--gpus|--device\s*=?\s*nvidia|vllm|sglang|tgi|ollama)", "GPU / model-server container"),
    # Profilers and checkers that launch the workload themselves are as heavy as the workload.
    (r"\bnsys\b\s+(profile|launch)\b", "Nsight Systems run of a workload"),
    (r"\bncu\b\s+(?!(-h|--help|-v|--version|--import|--list-[\w-]+|--query-[\w-]+)(\s|=|$))\S", "Nsight Compute run of a workload"),
    (r"\bperf\b\s+(record|stat)\b(?!.*\s(-p|--pid|-a|--all-cpus)(\s|=|$))", "perf run of a workload"),
    (r"\bpy-spy\b\s+record\b(?!.*\s(-p|--pid)(\s|=|$))", "py-spy run of a workload"),
    (r"\bcompute-sanitizer\b\s+(?!(-h|--help|--version)(\s|$))\S", "Compute Sanitizer run of a workload"),
    (r"\bllama_cpp\.server\b", "llama.cpp server"),
    (r"\b(mpirun|mpiexec)\b\s+\S", "MPI launcher"),
    (r"\blmdeploy\b\s+serve\b|\bmlc_llm\b\s+serve\b", "model server"),
    (r"\bjupyter\b\s+nbconvert\b.*--execute\b|\bpapermill\b\s+\S", "notebook execution"),
    (r"\bpython[\d.]*\s+-c\b.*(\bLLM\(|AsyncLLMEngine|from_pretrained\(|\bpipeline\()", "inline Python that loads a model"),
]
RUNNERS = re.compile(r"^(python[\d.]*|bash|sh|zsh|uv|env|nohup|setsid|time|nice|taskset|numactl|timeout|xargs|exec|stdbuf|"
                     r"chrt|ionice|systemd-run|watch|srun)$")
# The example workloads are heavy wherever they run, recipe or not. Running one is heavy; reading or editing it is not.
WORKLOADS = {"serve_bench.py", "train_bench.py", "bench_http.py", "bench_ort.py"}
CHECK_ONLY_MODULES = {"py_compile", "compileall", "pyflakes", "flake8", "pylint", "mypy", "black", "ruff", "pycodestyle", "tabnanny"}
GUARDED = re.compile(r"\bperfctl(\.py)?\b\s+(--perf-dir\s+\S+\s+)?(capture|guard|profile|start|measure|check|where|time|close|finish)\b")


def classify(cmd: str) -> list[str]:
    return [what for pat, what in HEAVY_PATTERNS if re.search(pat, cmd)]


def _known_small(perf_dir: Path, recipe: dict) -> bool:
    """A light mission's program that the guard measured at a small part of what is safe here: Claude may time it directly.

    Before the first measurement nobody knows, so it counts as heavy like any recipe."""
    try:
        base = json.loads((perf_dir / "baseline.json").read_text())
        peak, limits = base.get("peak") or {}, recipe.get("limits") or {}
        return (recipe.get("name") == "light-main" and peak["rss_gb"] <= 0.25 * peak["cap_gb"]
                and (peak.get("gpu_gb") or 0) <= 0.5 * float(limits.get("vram_gb") or 0))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def recipe_scripts(perf_dir) -> set[str]:
    """Script names that a mission's recipes run or hash: running one directly is running the workload."""
    names: set[str] = set()
    if not perf_dir:
        return names
    for p in sorted(Path(perf_dir).glob("recipes/*.json")):
        try:
            r = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if _known_small(Path(perf_dir), r):
            continue
        cmd = r.get("command") or []
        cmd = cmd if isinstance(cmd, list) else str(cmd).split()
        for t in [*cmd, *(r.get("hash_files") or [])]:
            if isinstance(t, str) and t.endswith((".py", ".sh")):
                names.add(Path(t).name)
    return names


def _runs_script(tokens: list[str], names: set[str]) -> bool:
    """True when the command executes one of the scripts (not when it only reads or edits it)."""
    if not names or not tokens:
        return False
    first = Path(tokens[0]).name
    if first in names:
        return True
    if first.startswith("python") and len(tokens) > 2 and tokens[1] == "-m" and tokens[2] in CHECK_ONLY_MODULES:
        return False  # compiles or lints the file without running it (python -m cProfile would run it, so it is not listed)
    return bool(RUNNERS.match(first)) and any(Path(t).name in names for t in tokens[1:])


def _guarded(tokens: list[str]) -> bool:
    """True when perfctl capture/guard/profile is the program being run, so everything after it is its job."""
    for i, t in enumerate(tokens[:5]):
        if re.search(r"(^|/)perfctl(\.py)?$", t):
            return not classify(" ".join(tokens[:i])) and bool(GUARDED.match(" ".join(["perfctl", *tokens[i + 1:]])))
    return False


# A heredoc that only feeds a file (cat > f <<EOF ... EOF) writes text; it runs nothing that the text names.
HEREDOC_TO_FILE = re.compile(r"(^|\n|;|&&)\s*(cat|tee)\b[^\n|]*<<-?\s*['\"]?(\w+)['\"]?[^\n|]*\n.*?\n\s*\3\s*(?=\n|$)", re.S)


# Programs that only look at processes or text: `pgrep -af "vllm serve"` names a server, it does not start one.
# Not exempt when the line pipes text into an interpreter, which would run what they print.
INSPECTORS = {"pgrep", "pkill", "ps", "grep", "egrep", "fgrep", "rg", "ls", "which", "man", "file", "stat", "wc", "jq", "less", "head", "tail"}
PIPE_TO_SHELL = re.compile(r"\|\s*(bash|sh|zsh|python[\d.]*|xargs|source|\.)\b")


def _json(token: str) -> bool:
    if token[:1] not in "{[":
        return False
    try:
        return isinstance(json.loads(token), (dict, list))
    except ValueError:
        return False


def _strip_file_heredocs(cmd: str) -> str:
    def keep_head(mm):
        return mm.group(0).split("\n", 1)[0].split("<<", 1)[0]
    return HEREDOC_TO_FILE.sub(keep_head, cmd)


def _guarded_line(heavy: list, perf_dir) -> str:
    """The refused command as it may run, when it is the mission's own and stands alone: Claude wanted to see what it prints."""
    if len(heavy) != 1 or heavy[0][1] != ["recipe workload"] or heavy[0][0].get("nested"):
        return ""
    try:
        r = json.loads((Path(perf_dir) / "recipes" / "main.json").read_text())
        limits, device = r["limits"], r["device"]
        gb = float(limits["memory_gb"])
        vram = f" --vram-gb {float(limits['vram_gb']):g}" if limits.get("vram_gb") else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    tokens = heavy[0][0]["tokens"]
    tokens = tokens[1:] if tokens[0] == "time" else tokens
    tokens = tokens[:next((i for i, t in enumerate(tokens) if re.match(r"\d*[<>]", t)), len(tokens))]
    return f"This is the mission's own program. To see what it prints, run: `perfctl guard --memory-gb {gb:g} --device {device}{vram} -- {shlex.join(tokens)}`. "


def decide(cmd: str, perf_dir=None) -> dict:
    if os.environ.get("AIPERF_HEAVY_GATE", "on").strip().lower() in ("off", "0", "false", "no"):
        return {"allow": True, "what": None, "reason": "heavy gate disabled"}
    def said(s: dict) -> str:
        """The command without its JSON arguments, which are data that a program is given (a report, a request), and without where its output goes."""
        toks = s["tokens"]
        if s.get("nested"):
            return s["text"] if not any(map(_json, toks)) else " ".join(t for t in toks if not _json(t))
        return " ".join(t for i, t in enumerate(toks) if not _json(t) and not re.match(r"\d*(?:>>?|<)", t) and not (i and re.fullmatch(r"\d*(?:>>?|<)", toks[i - 1])))

    # Judge each command in the line: a guard on one does not cover its neighbour.
    names = recipe_scripts(perf_dir)

    def workload(tokens):
        if _runs_script(tokens, WORKLOADS):
            return ["aiperf benchmark workload"]
        return ["recipe workload"] if _runs_script(tokens, names) else []

    # Asking a tool for its help or version starts nothing: `py-spy record --help` was blocked on the laptop run.
    to_shell = bool(PIPE_TO_SHELL.search(cmd))

    def harmless(s):
        if s.get("nested"):
            return False
        t = s["tokens"]
        if "--help" in t or "--version" in t or (len(t) > 1 and t[-1] in ("-h", "help", "-V")):
            return True  # short flags only at the end: `grep -h` means something else
        return not to_shell and bool(s["tokens"]) and Path(s["tokens"][0]).name in INSPECTORS

    heavy = [(s, [] if harmless(s) else classify(said(s)) or workload(s["tokens"])) for s in segments(_strip_file_heredocs(cmd))]
    heavy = [(s, h) for s, h in heavy if h]
    hits = [what for _, h in heavy for what in h]
    if not hits:
        return {"allow": True, "what": None, "reason": "not a heavy job"}
    if all(_guarded(s["tokens"]) for s, _ in heavy) and not re.search(r"&\s*$|\bnohup\b|\bsetsid\b|\bdisown\b", cmd):
        return {"allow": True, "what": ", ".join(hits), "reason": "runs under the resource guard"}
    return {"allow": False, "what": ", ".join(hits),
            "reason": _guarded_line(heavy, perf_dir) + "Heavy jobs run only under the resource guard so they cannot exhaust RAM or starve the desktop: "
                      "`perfctl inventory` first, then `perfctl capture --recipe ...` (preflight + guard) or "
                      "`perfctl guard --memory-gb <peak RAM GB> --device gpu|cpu [--vram-gb <peak GPU GB>] -- <command>`. "
                      "Do not background it (&, nohup)."}
