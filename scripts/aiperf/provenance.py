"""What an experiment ran on and with, stored next to its result, and how to run it again.

`.perf/provenance/<id>.json` holds one environment: aiperf, the project's commit, Python and packages, OS, hardware, driver, CUDA, model, recipe and
settings. The id is the hash of its content, so runs in the same environment share a file, and an edited file no longer fits its name.
Values of variables that may hold a secret are never stored, only their names.
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import jobenv, redact, snapshot
from .state import Mission, read_json, recipe_hash, stable_hash, write_json

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = ("torch", "torchvision", "torchaudio", "torch_xla", "jax", "jaxlib", "tensorflow", "vllm", "sglang", "transformers", "tokenizers", "diffusers",
            "accelerate", "deepspeed", "peft", "datasets", "safetensors", "triton", "flash-attn", "xformers", "bitsandbytes", "tensorrt", "tensorrt_llm",
            "onnx", "onnxruntime", "onnxruntime-gpu", "llama-cpp-python", "cupy-cuda12x", "cupy-cuda13x", "nvidia-nccl-cu12", "nvidia-nccl-cu13", "numba",
            "numpy", "scipy", "pandas", "polars", "pyarrow", "scikit-learn", "faiss-cpu", "faiss-gpu-cu12", "ray", "mpi4py")
# Settings of the shell, the login or a package manager: they do not change how a program runs, and some hold an address with a login.
NOT_SETTINGS = ("LC_", "XDG_", "PIP_", "UV_", "POETRY_", "COMPOSE_", "NVM_", "PYENV_", "AIPERF_", "HF_TOKEN")
SETTINGS = {"LD_LIBRARY_PATH", "LD_PRELOAD", "CC", "CXX", "CFLAGS", "CXXFLAGS", "LDFLAGS", "RUSTFLAGS", "GOMAXPROCS", "GOGC", "GOMEMLIMIT", "JAVA_OPTS",
            "NODE_OPTIONS", "VIRTUAL_ENV", "WORLD_SIZE", "LOCAL_WORLD_SIZE", "NNODES", "LIBTPU_INIT_ARGS"}
# Runs in the program's own Python and imports none of the packages.
ASK = """import importlib.metadata as md, importlib.util as iu, json, os, platform, re, sys
v = {}
for n in sys.argv[1:]:
    try: v[n] = md.version(n)
    except Exception: pass
c = None
try:
    p = os.path.join(os.path.dirname(iu.find_spec("torch").origin), "version.py")
    c = re.search(r"cuda[^=]*= *'([\\d.]+)'", open(p).read()).group(1)
except Exception: pass
print(json.dumps({"python": platform.python_version(), "packages": v, "torch_cuda": c}))
"""


def _said(cmd: list, cwd=None, env=None, timeout: float = 10) -> str | None:
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return None
    return r.stdout if r.returncode == 0 else None


def _git(folder: Path, *args: str) -> str | None:
    # A project's own Git settings can name programs to run (fsmonitor, an external diff): none of them is started here.
    return _said(["git", "-C", str(folder), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args], env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))


def _commit(folder: Path) -> dict:
    head = _git(folder, "rev-parse", "HEAD")
    if not head:
        return {"commit": None}
    names = [line[3:] for line in (_git(folder, "status", "--porcelain", "--untracked-files=normal", "--", ".") or "").splitlines()]
    names = [n for n in names if ".perf/" not in n and "__pycache__" not in n]
    return {"commit": head.strip(), "uncommitted": names[:50], **({"uncommitted_count": len(names)} if len(names) > 50 else {})}


@functools.lru_cache(maxsize=1)
def harness() -> dict:
    """Which aiperf measured and judged. An installed plugin has no Git folder, so the files count too."""
    code = hashlib.sha256()
    for p in sorted((ROOT / "scripts").rglob("*.py")):
        code.update(p.relative_to(ROOT).as_posix().encode() + b"\0" + p.read_bytes())
    top = _git(ROOT, "rev-parse", "--show-toplevel")
    mine = bool(top) and Path(top.strip()).resolve() == ROOT
    return {"version": (read_json(ROOT / ".claude-plugin" / "plugin.json") or {}).get("version"), "commit": _commit(ROOT)["commit"] if mine else None,
            "code": code.hexdigest()[:16]}


def _python_of(cmd: list, cwd: Path, env: dict) -> str | None:
    """The Python that runs this command, or None when it is another kind of program."""
    is_python = re.compile(r"(python|pypy)[\d.]*").fullmatch
    for word in cmd:
        name = Path(str(word)).name
        if is_python(name):
            return str(cwd / word) if "/" in str(word) else shutil.which(name, path=env.get("PATH"))
    first = str(cmd[0])
    path = cwd / first if "/" in first else Path(shutil.which(first, path=env.get("PATH")) or first)
    try:
        with open(path, "rb") as f:
            line = f.readline(300).decode("utf-8", "replace")
    except OSError:
        return None
    words = line[2:].split() if line.startswith("#!") else []  # a script such as torchrun names its Python
    if words and Path(words[0]).name == "env":
        words = [shutil.which(words[-1], path=env.get("PATH")) or ""]
    return words[0] if words and is_python(Path(words[0]).name) else None


def _software(cmd: list, cwd: Path, env: dict) -> dict:
    python = _python_of(cmd, cwd, env)
    said = _said([python, "-c", ASK, *PACKAGES], cwd="/", env=env) if python else None
    try:
        return dict(json.loads(said or ""), python_path=python)
    except ValueError:
        return {"python": None, "packages": {}, "note": f"`{Path(str(cmd[0])).name}` runs no Python that perfctl can ask (a container, a shell script or a "
                                                        "compiled program): the versions inside it are not known"}


def _hardware(hw: dict) -> dict:
    host, cpu, nv = hw.get("host") or {}, hw.get("cpu") or {}, hw.get("nvidia") or {}
    gpus = [{"name": g.get("name"), "memory_mb": g.get("memory.total")} for g in nv.get("gpus") or []]
    if not gpus:
        gpus = [{"name": g.get("name") or g.get("card_series") or g.get("model"), "memory_mb": None} for g in (hw.get("amd") or {}).get("gpus") or []]
    return {"os": host.get("os"), "kernel": host.get("kernel"), "arch": host.get("arch"), "virtualization": host.get("virtualization"),
            "cpu": cpu.get("model"), "logical_cpus": cpu.get("logical_cpus"), "usable_cpus": cpu.get("usable_cpus"), "governor": cpu.get("governor"),
            "memory_gb": (hw.get("memory") or {}).get("total_gb"), "gpus": gpus, "gpu_count": len(gpus),
            "driver": ((nv.get("gpus") or [{}])[0]).get("driver_version"), "driver_cuda": nv.get("driver_cuda"),
            "cuda_toolkit": (hw.get("software") or {}).get("nvcc"), "tpu": (hw.get("tpu") or {}).get("type")}


def _model(inv: dict, recipe: dict, env: dict) -> dict:
    name = inv.get("model")
    out = {"name": name, "revision": inv.get("model_revision") or recipe.get("model_revision"), "engine": inv.get("engine"), "framework": inv.get("framework"),
           "workload": inv.get("workload")}
    if not out["revision"] and isinstance(name, str) and re.fullmatch(r"[\w.-]+/[\w.-]+", name):  # what a download of `main` gave this machine
        home = Path(env.get("HF_HOME") or Path.home() / ".cache/huggingface")
        ref = Path(env.get("HF_HUB_CACHE") or home / "hub") / f"models--{name.replace('/', '--')}" / "refs/main"
        try:
            out["revision"] = ref.read_text().strip()[:64]
        except OSError:
            pass
    return out


def settings(env: dict) -> dict:
    """The variables that can change speed or results, without anything that may be a secret."""
    return {k: redact.clean(str(v)) for k, v in sorted(env.items())
            if (k in SETTINGS or k.startswith(jobenv.PREFIXES)) and not k.startswith(NOT_SETTINGS) and not redact.is_secret(k, str(v))}


def _bench(m: Mission) -> tuple[dict, list]:
    """The benchmark scripts live in .perf/bench, outside the project's snapshots, so their contents are kept here."""
    files, not_kept, objects = {}, [], snapshot.store(m) / "objects"
    for p in sorted((m.root / "bench").rglob("*")):
        if not p.is_file() or p.is_symlink() or "__pycache__" in p.parts:
            continue
        name = p.relative_to(m.root).as_posix()
        if p.stat().st_size > snapshot.MAX_FILE or len(files) >= 200:
            not_kept.append(name)
            continue
        data = p.read_bytes()
        files[name] = {"sha": hashlib.sha256(data).hexdigest(), "mode": p.stat().st_mode & 0o777}
        if not (objects / files[name]["sha"]).exists():
            tmp = objects / f".{os.getpid()}.tmp"
            tmp.write_bytes(data)
            tmp.replace(objects / files[name]["sha"])
    return files, not_kept


def describe(m: Mission, recipe: dict, folder: Path, cmd: list, cwd: Path, env: dict, hw: dict | None, extra: dict | None = None) -> dict:
    """The environment of one run. `folder` is the recipe's."""
    platform = m.inventory().get("platform")
    away = {"python": None, "packages": {}, "note": f"the program runs on another machine ({platform}), whose versions are not read"}
    bench, not_kept = _bench(m)
    return redact.deep({
        "schema": "aiperf.provenance/1", "aiperf": harness(), "project": _commit(snapshot.project(m)), "hardware": _hardware(hw or {}),
        "software": away if platform in ("cluster", "edge-remote") else _software(cmd, cwd, env), "model": _model(m.inventory(), recipe, env),
        "recipe_hash": recipe_hash(recipe, folder / "recipe.json"), "recipe": recipe, "recipe_folder": str(folder.resolve()), "settings": settings(env),
        "passed_by_name": sorted(recipe.get("pass_env") or []), "bench": bench, **({"bench_not_kept": not_kept} if not_kept else {}),
        **({"varied": {k: str(v) for k, v in extra.items()}} if extra else {})})


_SEEN: dict = {}


def record(m: Mission, recipe: dict, folder: Path, cmd: list, cwd: Path, env: dict, extra: dict | None = None) -> str:
    """Store what this run uses and return its id. Asked once per command: the rounds of one comparison share it."""
    key = (str(m.root.resolve()), recipe_hash(recipe, folder / "recipe.json"), stable_hash({k: str(v) for k, v in (extra or {}).items()}))
    if key not in _SEEN:
        doc = describe(m, recipe, folder, cmd, cwd, env, read_json(m.root / "inventory" / "hardware.json"), extra)
        path = m.root / "provenance" / f"{stable_hash(doc)}.json"
        if not path.exists():
            path.parent.mkdir(exist_ok=True)
            write_json(path, doc)
        _SEEN[key] = path.stem
    return _SEEN[key]


def read(m: Mission, pid: str | None) -> dict | None:
    """A stored environment, or None when there is none or it was changed after it was written."""
    doc = read_json(m.root / "provenance" / f"{pid}.json") if pid and re.fullmatch(r"\w+", str(pid)) else None
    return doc if doc and stable_hash(doc) == pid else None


def _flat(x, at: str = "") -> dict:
    if isinstance(x, dict) and x:
        return {k: v for name, y in x.items() for k, v in _flat(y, f"{at}.{name}" if at else str(name)).items()}
    return {at: x}


def differences(a: dict | None, b: dict | None) -> list[str]:
    """What differs between two environments, apart from the project's files, which the change is about."""
    parts = ("aiperf", "hardware", "software", "model", "settings", "bench")
    if not a or not b:
        return []
    fa, fb = (_flat({p: d.get(p) for p in parts}) for d in (a, b))
    return [f"{k}: {fa.get(k)} and {fb.get(k)}" for k in sorted({*fa, *fb}) if fa.get(k) != fb.get(k)]


def missing(doc: dict) -> list[str]:
    """What the record cannot say, so that nobody takes it for complete."""
    hw, sw = doc["hardware"], doc["software"]
    out = [] if doc["project"]["commit"] else ["the project's commit (there is no Git commit here); the copies of its files stand in for it"]
    if not sw.get("python"):
        out.append(f"versions of the program's software: {sw.get('note')}")
    if doc["model"]["name"] and not doc["model"]["revision"]:
        out.append("the exact revision of the model (name it as `model_revision` in .perf/workload.json)")
    if not hw["os"]:
        out.append("the hardware (`perfctl inventory` was not run)")
    if doc["recipe"].get("device") == "gpu" and not hw["gpus"]:
        out.append("the GPU")
    out += [f"{f}: too large to keep a copy" for f in doc.get("bench_not_kept") or []]
    return out


# ---------------------------------------------------------------- run it again

def _private(name: str) -> bool:
    n = Path(name).name.lower()
    return n.startswith((".env", "id_rsa", "id_ed25519", "credentials", ".netrc", ".npmrc", ".pypirc")) or n.endswith((".pem", ".key", ".p12", ".pfx"))


def experiment(m: Mission, n: int) -> dict:
    """Everything that is stored about iteration n, as one object. Raises ValueError when there is nothing to repeat."""
    v = read_json(m.verdict_path(n))
    if not v:
        raise ValueError(f"there is no verdict on iteration {n}")
    runs = {}
    for side in ("before", "after"):
        p = Path(str(v.get(f"{side}_run")))
        runs[side] = read_json(p if p.is_absolute() else snapshot.project(m) / p) or read_json(m.root / "runs" / p.name) or {}
    env = {s: read(m, r.get("provenance")) for s, r in runs.items()}
    return {"iteration": n, "verdict": v, "contract": read_json(m.contract_path(n)) or {}, "runs": runs, "environment": env,
            "files": {s: snapshot.manifest(m, n, s) for s in ("before", "after")}}


def _again(m: Mission, doc: dict, to: Path) -> dict:
    """The recipe for a copy of the project: the same, except that paths into the old project folder now lead into the copy."""
    old = str(snapshot.project(m))
    moved = json.loads(re.sub(re.escape(json.dumps(old)[1:-1]) + r'(?=[/"\s:])', lambda _: json.dumps(str(to))[1:-1], json.dumps(doc["recipe"])))
    try:  # a recipe can lie outside .perf/recipes: its relative folder is kept as seen from there
        rel = os.path.relpath((Path(doc["recipe_folder"]) / moved.get("cwd", ".")).resolve(), old) if not os.path.isabs(moved.get("cwd", ".")) else None
    except ValueError:
        rel = None
    if rel is not None:
        moved["cwd"] = os.path.relpath(to / rel, to / ".perf" / "recipes")
    return moved


def write_copy(m: Mission, x: dict, to: Path) -> dict:
    """Both versions of the project with the recipe and the benchmark, in a new folder. Returns what could not be copied."""
    root = snapshot.project(m)
    to = to.resolve()
    if to == root or root in to.parents:
        raise ValueError("choose a folder outside the project, or the copies become part of it")
    if to.exists() and any(to.iterdir()):
        raise ValueError(f"{to} is not empty")
    if not all(x["files"].values()):
        raise ValueError(f"there are no copies of the project's files for iteration {x['iteration']}. The printed steps still say what was run")
    left: dict = {"too_large": [], "private": []}
    to.mkdir(mode=0o700, parents=True, exist_ok=True)
    for side, man in x["files"].items():
        doc = x["environment"][side]
        for f, row in man["files"].items():
            if _private(f):
                left["private"].append(f)
            elif row["sha"].startswith("unstored:"):
                left["too_large"].append(f)
            elif row["sha"].startswith("link:"):
                snapshot._put_link(to / side / f, row["sha"])
            else:
                snapshot._put(m, to / side / f, row)
        for f, row in doc["bench"].items():
            snapshot._put(m, to / side / ".perf" / f, row)
        write_json(to / side / ".perf" / "recipes" / "main.json", _again(m, doc, to / side))
        if m.inventory():
            write_json(to / side / ".perf" / "workload.json", m.inventory())
    return {k: sorted(set(v)) for k, v in left.items() if v}


def _num(x) -> str:
    return f"{x:.4g}" if isinstance(x, (int, float)) else "?"


def steps(m: Mission, x: dict, perfctl: str, folder: Path | None, left: dict | None, now: dict | None) -> str:
    """The record of one experiment and the commands that run it again, as Markdown."""
    v, c, o = x["verdict"], x["contract"], x["verdict"].get("outcome") or {}
    env, n = x["environment"]["after"], x["iteration"]
    change = v.get("change") or (c.get("change") or {}).get("summary")
    unit = (x["runs"]["after"].get("outcome") or {}).get("unit") or ""
    L = [f"# Experiment {n}: {change}", "", "## Result", "", f"- Decision: {v['verdict']}. {v.get('reason')}"]
    if c.get("hypothesis"):
        L.append(f"- Reason for the change: {c['hypothesis']}")
    if o:
        side = lambda s: f"{_num(s['median'])} {unit}".rstrip() + f" ({s['n']} runs, noise {s['noise_pct']:.1f}%)"  # noqa: E731
        L.append(f"- Before: {side(o['before'])}. After: {side(o['after'])}. Gain {o['gain_pct']:+.1f}%")
    L += [f"- Check {g['name']}: {g.get('check')} ({'held' if g.get('held') else 'BROKEN'})" for g in v.get("guards") or []]
    if (v.get("answer") or {}).get("by") == "nobody":
        L.append(f"- The answer was **not checked**: {v['answer'].get('waived_by')} decided to go without ({v['answer'].get('reason')})")
    L.append(f"- Judged {v.get('judged_at')}")
    if not env or not x["environment"]["before"]:
        return "\n".join(L + ["", "This experiment has no complete record of its environment: it was measured before perfctl stored one, or the record was "
                              "changed afterwards. It cannot be repeated from the record.", ""])
    hw, sw = env["hardware"], env["software"]
    gpus = ", ".join(f"{g['name']}" for g in hw["gpus"])
    L += ["", "## Environment", "",
          f"- aiperf {env['aiperf']['version']}, commit {env['aiperf']['commit'] or 'not known'}, code {env['aiperf']['code']}",
          f"- Project commit {env['project']['commit'] or 'none'}" + (f", with {env['project'].get('uncommitted_count') or len(env['project']['uncommitted'])} "
                                                                   "uncommitted files" if env["project"].get("uncommitted") else ""),
          f"- {hw['os']}, kernel {hw['kernel']}, {hw['cpu']}, {hw['logical_cpus']} CPUs, {hw['memory_gb']} GB",
          f"- GPUs: {hw['gpu_count']}" + (f" ({gpus}), driver {hw['driver']}, driver CUDA {hw['driver_cuda']}, toolkit {hw['cuda_toolkit'] or 'none'}" if hw["gpus"] else ""),
          f"- Python {sw.get('python') or 'not known'}" + (f", PyTorch built for CUDA {sw['torch_cuda']}" if sw.get("torch_cuda") else "")]
    if sw.get("packages"):
        L.append("- Packages: " + ", ".join(f"{k} {ver}" for k, ver in sorted(sw["packages"].items())))
    if env["model"]["name"]:
        L.append(f"- Model {env['model']['name']}, revision {env['model']['revision'] or 'not known'}, engine {env['model']['engine'] or 'none'}")
    if env["settings"]:
        L.append("- Settings: " + ", ".join(f"`{k}={val}`" for k, val in env["settings"].items()))
    if env["passed_by_name"]:
        L.append(f"- Variables that the program needs and whose values are not stored: {', '.join(env['passed_by_name'])}")
    L.append(f"- Recipe {env['recipe_hash']}")
    L += [f"- Differs between before and after: {d}" for d in differences(x["environment"]["before"], env)]
    L += [f"- Not known: {what}" for what in missing(env)]
    if now:
        gap = differences(env, now)
        L += ["", "## This machine now", ""] + ([f"- Changed since (then and now): {d}" for d in gap] or ["- The same as then."])
    L += ["", "## Run it again", ""]
    if not folder:
        L += [f"`{perfctl} reproduce {n} --to <new folder>` writes both versions of the project, the benchmark and the recipe into a new folder, with a README "
              "that holds the commands.", ""]
        return "\n".join(L)
    if left:
        L += [f"- Copy it yourself into both versions, {why}: {', '.join(left[k])}" for k, why in
              (("too_large", "it was too large to keep"), ("private", "it may hold a secret")) if left.get(k)]
    L += ["- Data, models and folders that Git ignores are not in the copies. Put them where the program expects them.",
          f"- Install the versions above first{', and set ' + ', '.join(env['passed_by_name']) if env['passed_by_name'] else ''}.", ""]
    old, here = str(snapshot.project(m)), {}
    L.append("```bash")
    for k, val in env["settings"].items():
        if redact.GONE in val or k == "VIRTUAL_ENV" or k in (env["recipe"].get("env") or {}):  # the recipe sets its own
            continue
        if old in val:  # such as PYTHONPATH: it must lead into the copy, not into the old folder
            here[k] = val
        else:
            L.append(f"export {k}={_quote(val)}")
    values = len((x["runs"]["after"].get("outcome") or {}).get("values") or [])
    times = max(1, round(values / max(1, int(env["recipe"].get("repeat", 1)) * _rows(x["runs"]["after"]))))
    for side in ("before", "after"):
        L += [f"cd {_quote(str(folder / side))}", f"{perfctl} init --title {_quote(f'repeat {n}, {side}')} --mode full", f"{perfctl} inventory"]
    order = ["before", "after"] if times == 1 else [s for r in range(min(times, 12)) for s in (("before", "after") if r % 2 == 0 else ("after", "before"))]
    seen = {"before": 0, "after": 0}
    for side in order:
        seen[side] += 1
        own = "".join(f"{k}={_quote(val.replace(old, str(folder / side)))} " for k, val in here.items())
        L.append(f"cd {_quote(str(folder / side))} && {own}{perfctl} capture --recipe .perf/recipes/main.json --out .perf/runs/again-{seen[side]}.json")
    L += ["```", "", "Compare the medians that the runs print with the result above. On other hardware compare the gain, not the times.", ""]
    return "\n".join(L)


def _rows(run: dict) -> int:
    """How many values one start of the program gave."""
    values, starts = len((run.get("outcome") or {}).get("values") or []), int(run.get("starts") or 1)
    if run.get("rounds"):
        values = values // max(1, len(run["rounds"]))
    return max(1, values // max(1, starts))


def _quote(text: str) -> str:
    import shlex
    return shlex.quote(text)
