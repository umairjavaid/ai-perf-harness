"""One real profile of a GPU program before its first change (umair, Dec 29 2026: "why does it not forces it to use the profiler").

`perfctl profile --device gpu -- <command>` takes a short sample with Nsight Systems, or with the PyTorch profiler where Nsight Systems is missing, and prints how the GPU's time is
used. After /perf the first change of a program that uses the GPU waits until such a profile, or a try that failed, is on record. Never for a system that is reached through commands or
serves live users, and at most three times, so that a missing tool stops no work."""
from __future__ import annotations

import contextlib
import os
import re
import shlex
import shutil
from pathlib import Path

from . import goodput, tools
from .state import now_iso, read_json, write_json

USES = re.compile(r"\bcuda\b|\bcupy\b|\.cuda\(|\bnvcc\b|\bvllm\b|\bpynvml\b|\bcudf\b|\btriton\b|\brocm\b|\bhipcc\b|#include\s*<cuda", re.I)
LIBRARIES = (r"(?:torch\w*|pytorch_lightning|lightning|tensorflow|tf_keras|keras|jax|flax|transformers|sentence_transformers|diffusers|accelerate|deepspeed|vllm|sglang|llama_cpp|ctranslate2|"
             r"faster_whisper|whisper|ultralytics|onnxruntime|paddle|mxnet|cuml|cugraph|rmm|warp|moderngl|wgpu)\b")  # each may use a GPU, most of them with a silent way back to the CPU
NAMES_GPU = re.compile(USES.pattern + r"|(?<![a-z])gpus?(?![a-z])|CUDA_VISIBLE_DEVICES|\b(?:opencl|pyopencl|sycl|nvenc|nvdec|hwaccel|torchrun|tensorrt|trtexec|ollama|llama-server|sglang)\b|\bCL/cl2?\.h"
                       r"|(?:^|[;\"'])[ \t]*(?:from|import)[ \t]+(?:[\w.]+(?:[ \t]+as[ \t]+\w+)?[ \t]*,[ \t]*)*" + LIBRARIES + r"|import(?:_module|__)\([\"']" + LIBRARIES, re.I | re.M)
LINKS_GPU = re.compile(rb"libcuda\.so|cudaRegisterFatBinary|libcudart|libamdhip64|libOpenCL\.so|libze_loader")
SOURCES = {".py", ".sh", ".c", ".cc", ".cpp", ".cxx", ".cu", ".h", ".hpp", ".cl", ".hip", ".rs", ".go", ".java", ".js", ".ts", ".jl", ".f90", ".toml", ".yaml", ".yml", ".cmake"}
PROFILES = re.compile(r"\bnsys\s+profile\b|torch\.profiler|\bProfilerActivity\b|\brocprof(?:v3)?\b|\bperfctl(?:\.py)?\b[^;&|]*\s(?:goodput\s|profile\s[^;&|]*--device[ =]gpu)", re.I)
SECONDS = (20, 120)  # a longer sample when the first one saw no kernel: loading a model takes time
MOST = 3
BARRED = re.compile(r"ERR_NVGPUCTRPERM|INSUFFICIENT_PRIVILEGES|permission denied|not permitted|requires? (?:root|admin\w*)|insufficient privileges", re.I)  # nothing that a second try changes
PYTHON = re.compile(r"(?:\S*/)?(?:pypy|python)[\d.]*$")


def has_gpu() -> bool:
    return bool(shutil.which("nvidia-smi") or shutil.which("rocm-smi")) or any(os.path.exists(p) for p in ("/dev/nvidiactl", "/dev/kfd", "/dev/dxg"))


def _texts(top: Path, at: Path, cmds: list[str]) -> list[str]:
    """The commands, the files that they name, and the modules of the project that these import."""
    return [*cmds, *[text for _, text in _sources(top, at, cmds)]]


def _sources(top: Path, at: Path, cmds: list[str]) -> list[tuple[Path, str]]:
    out, todo, seen = [], [], set()
    for c in cmds:
        for t in re.findall(r"[^\s'\"=;&|<>()]+", c):
            todo += [p for p in (at / t, top / t) if p.suffix in (".py", ".sh", ".cu", ".cpp", ".c", ".cc") and p.is_file()][:1]
        if m := re.search(r"\s-m\s+([\w.]+)", c):
            todo += [p for p in (at / (m.group(1).replace(".", "/") + ".py"), at / m.group(1).replace(".", "/") / "__main__.py") if p.is_file()]
    while todo and len(seen) < 60:
        p = todo.pop(0)
        if p.resolve() in seen:
            continue
        seen.add(p.resolve())
        with contextlib.suppress(OSError):
            if p.stat().st_size > 400_000:
                continue
            text = p.read_text(errors="replace")
            out.append((p, text))
            for name in re.findall(r"^\s*(?:from|import)\s+\.*([\w.]+)", text, re.M):
                rel = name.replace(".", "/")
                todo += [q for base in (p.parent, top) for q in (base / f"{rel}.py", base / rel / "__init__.py") if q.is_file()][:1]
            todo += [q for s in re.findall(r"[\"']([\w./-]+\.(?:py|cu))[\"']", text)[:20] if (q := p.parent / s).is_file()]
    return out


def _code(text: str) -> str:
    """The text without lines that are only a comment. `#include`, `#pragma`, `#!` and `#SBATCH` say something."""
    return "\n".join(x for x in text.splitlines() if not re.match(r"\s*(?://|#(?!include|pragma|!|SBATCH))", x))


def _project_files(top: Path, most: int = 3000):
    skip = {"node_modules", "__pycache__", "venv", "env", "site-packages", "dist", "build", "target"}
    for folder, dirs, files in os.walk(top):
        dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
        for f in sorted(files):
            if Path(f).suffix.lower() in SOURCES or f in ("Makefile", "Dockerfile", "Pipfile", "CMakeLists.txt") or re.match(r"requirements.*\.txt$", f):
                yield Path(folder) / f
                most -= 1
                if not most:
                    return


def sign_of_a_gpu(top: Path, at: Path, cmd: list | str) -> str | None:
    """What says that this command may use a GPU, or None: a word in the command, in the project's files that it runs, or in a compiled program. When the command names no file that can be
    read (`make bench`, `cargo run`), the whole project is looked through. A library that is installed elsewhere is not read, so None is no proof."""
    text = cmd if isinstance(cmd, str) else shlex.join(str(x) for x in cmd)
    if m := NAMES_GPU.search(text):
        return f"the command names `{m.group(0).strip()}`"
    def named(p: Path, t: str) -> str | None:
        m = NAMES_GPU.search(_code(t))
        return f"{os.path.relpath(p, top)} names `{' '.join(m.group(0).split())}`" if m else None
    words = {w for w in re.findall(r"[^\s'\"=;&|<>()]+", text)}
    files = {p.resolve() for w in words for p in (at / w, top / w) if p.is_file()} | {Path(p) for w in text.split()[:1] if (p := shutil.which(w))}
    for p in sorted(files):
        if p.suffix == ".cu":
            return f"{p.name} is a CUDA program"
        with contextlib.suppress(OSError):
            with open(p, "rb") as f:
                if f.read(4) == b"\x7fELF" and (m := LINKS_GPU.search(f.read(200_000_000))):
                    return f"the program {p.name} uses `{m.group(0).decode()}`"
    read = _sources(top, at, [text])
    started = [n for _, t in read for n in re.findall(r"[\"']([\w./-]+\.(?:py|sh|cu|cpp|cc|c))[\"']", t)]  # by a benchmark script, from the folder where the command starts
    for p, t in [*read, *(_sources(top, at, [" ".join(started)]) if started else [])]:
        if said := named(p, t):
            return said
    for p in _project_files(top) if not read else ():
        with contextlib.suppress(OSError):
            if said := named(p, p.read_text(errors="replace")[:400_000]):
                return said
    return None


def before_the_first_change(top: Path, d: Path, rows: list[dict], cmd: str | None, at: str, perfctl: Path) -> str | None:
    """What to send Claude back with, or None. `cmd`: the command that measures the program, when one did; `at`: its folder in the project."""
    asked = read_json(d / "gpu-profile-asked.json") or 0
    if (d / "gpu-profile.json").exists() or asked >= MOST or not has_gpu():
        return None
    runs = [r["cmd"] for r in rows if not r.get("change")][-40:]
    texts = _texts(top, top / at, [cmd] if cmd else runs)
    if not any(USES.search(t) for t in texts):
        return None
    if any(PROFILES.search(t) for r in runs for t in ([r] if not re.search(r"\.py\b", r) else _texts(top, top / at, [r])[:3])):
        return None
    write_json(d / "gpu-profile-asked.json", asked + 1)
    go = "" if at in ("", ".") else f"cd {shlex.quote(at)} && "
    run = f"{go}python3 {perfctl} profile --device gpu -- {cmd or '<the command that runs the program>'}"
    return (f"aiperf: this program uses the GPU, and no profile shows yet how its time is used. Before the first change run `{run}`. It takes a short sample with Nsight Systems or the PyTorch profiler and prints how long the GPU works, "
            "copies and waits, and its largest kernels. If that cannot work here, it notes the reason, and the change goes through then. "
            "Nothing in this call ran and nothing was changed")


def commands(cmd: list[str], out: Path, seconds: float) -> list[tuple[str, list[str], Path]]:
    """[(tool, the command under it, the file it writes)], the best first."""
    got = []
    if nsys := tools.which("nsys"):
        rep = out.with_suffix(".nsys-rep")
        got.append(("Nsight Systems", [nsys, "profile", "-t", "cuda,nvtx", "--sample=none", f"--duration={seconds:g}", "--kill=sigterm", "--force-overwrite=true", "-o", str(out.with_suffix("")), *cmd], rep))
    i = next((k for k, t in enumerate(cmd) if PYTHON.match(t)), None)
    if i is not None and all(re.match(r"env$|\w+=", t) for t in cmd[:i]):
        j = i + 1
        while j < len(cmd) and cmd[j].startswith("-") and cmd[j] not in ("-m", "-c"):
            j += 2 if cmd[j] in ("-X", "-W") else 1
        if j < len(cmd) and cmd[j] != "-c":
            trace = out.with_suffix(".trace.json")
            got.append(("the PyTorch profiler", [*cmd[:j], str(Path(__file__).with_name("torchtrace.py")), str(trace), f"{seconds:g}", *cmd[j:]], trace))
    return got


def take(cmd: list[str], out: Path, run) -> tuple[dict | None, str]:
    """(what the profile shows, or None; why there is none). `run(argv, seconds)` runs a command under the guard and returns (exit code, what it printed)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    why = [] if commands(cmd, out, 1) else ["Nsight Systems is not installed (`perfctl tools --install` can set it up without sudo), and the PyTorch profiler needs a Python program"]
    for k in range(len(commands(cmd, out, 1))):
        for seconds in SECONDS:
            tool, argv, file = commands(cmd, out, seconds)[k]
            file.unlink(missing_ok=True)
            code, said = run(argv, seconds)
            said_run = said
            if not file.is_file():
                last = [x.strip() for x in said.splitlines() if BARRED.search(x)][:1] or [x.strip() for x in said.strip().splitlines() if x.strip()][-1:]
                why.append(f"{tool} wrote no trace (exit {code}): {' '.join(last)[:300] or 'it printed nothing'}")
                break
            if file.suffix == ".nsys-rep":
                lite = file.with_suffix(".sqlite")
                lite.unlink(missing_ok=True)
                code, said = run([argv[0], "export", "--type", "sqlite", "--output", str(lite), str(file)], 300)
                if not lite.is_file():
                    why.append(f"its report could not be exported (exit {code}): {said.strip()[-300:]}")
                    break
                file = lite
            try:
                return dict(goodput.read(file), file=str(file), sampled_s=seconds), ""
            except ValueError as e:
                barred = next((x.strip()[:300] for x in said_run.splitlines() if BARRED.search(x)), None)
                why.append(f"{tool}: {e}" + (f". It printed: {barred}" if barred else ""))
                if barred or "no GPU kernel" not in str(e):
                    break
    return None, "; ".join(dict.fromkeys(why))


def note(d: Path, doc: dict | None, why: str) -> None:
    write_json(d / "gpu-profile.json", {"at": now_iso(), **({"file": doc["file"]} if doc else {"not_measured": why[:1000]})})
