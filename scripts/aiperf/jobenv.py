"""The environment a job gets: an allow list, so that logins and keys in the user's shell do not reach every program (F5).

A recipe adds a variable by name: `"pass_env": ["HF_TOKEN"]`. The name is stored and shown, the value never is.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import redact

NAMES = set("""PATH HOME USER LOGNAME SHELL LANG LANGUAGE TZ TERM COLUMNS TMPDIR TMP TEMP PWD HOSTNAME CLAUDECODE VIRTUAL_ENV
 LD_LIBRARY_PATH LD_PRELOAD LIBRARY_PATH DYLD_LIBRARY_PATH CPATH C_INCLUDE_PATH CPLUS_INCLUDE_PATH PKG_CONFIG_PATH MANPATH
 CC CXX FC LD AR CFLAGS CXXFLAGS CPPFLAGS LDFLAGS FFLAGS MAKEFLAGS JAVA_HOME JAVA_OPTS JAVA_TOOL_OPTIONS GOPATH GOROOT GOCACHE GOFLAGS GOMAXPROCS GOGC GOMEMLIMIT
 CARGO_HOME RUSTUP_HOME RUSTFLAGS NODE_PATH NODE_ENV NODE_OPTIONS DBUS_SESSION_BUS_ADDRESS DOCKER_HOST DOCKER_CONTEXT DOCKER_CONFIG DOCKER_BUILDKIT
 HTTP_PROXY HTTPS_PROXY NO_PROXY ALL_PROXY http_proxy https_proxy no_proxy all_proxy SSL_CERT_FILE SSL_CERT_DIR REQUESTS_CA_BUNDLE CURL_CA_BUNDLE NODE_EXTRA_CA_CERTS
 MASTER_ADDR MASTER_PORT RANK WORLD_SIZE LOCAL_RANK LOCAL_WORLD_SIZE NODE_RANK NNODES NPROC_PER_NODE GROUP_RANK OPAL_PREFIX LIBTPU_INIT_ARGS""".split())
PREFIXES = tuple("""LC_ XDG_ CONDA_ MAMBA_ PYTHON PYENV_ UV_ PIP_ POETRY_ CMAKE_ NVM_ COMPOSE_ AIPERF_
 CUDA NVIDIA_ NVCC_ NV_ NCCL_ NVSHMEM_ RAPIDS_ CUPY_ CUDF_ RMM_ UCX_ UCC_ UCS_ OMPI_ PMI PMIX_ PRTE_ MPI I_MPI_ MV2_ FI_ GLOO_ SLURM_ SHARP_ IBV_
 OMP_ KMP_ GOMP_ MKL_ OPENBLAS_ BLIS_ GOTO_ VECLIB_ NUMEXPR_ NUMBA_ TBB_ NUMA_ POLARS_ ARROW_ MALLOC_ JEMALLOC_ TCMALLOC_ MIMALLOC_ GLIBC_
 TORCH PYTORCH_ XLA_ JAX_ TF_ TPU_ LIBTPU_ HF_ HUGGINGFACE_ TRANSFORMERS_ DIFFUSERS_ TOKENIZERS_ DATASETS_ SENTENCE_TRANSFORMERS_
 VLLM_ SGLANG_ LMCACHE_ TRITON_ TRTLLM_ TENSORRT ORT_ ONNX LLAMA_ GGML_ OLLAMA_ DEEPSPEED_ DS_ ACCELERATE_ MEGATRON_ FSDP_ RAY_ DALI_ TVM_
 HIP_ HSA_ ROCR_ ROCM_ ROCP_ AMD_ GPU_ OCL_ EGL_""".split())


def allowed(name: str, value: str) -> bool:
    if name in NAMES or name.startswith("LC_"):
        return True
    return name.startswith(PREFIXES) and not redact.is_secret(name, value)


def build(recipe: dict | None = None, extra: dict | None = None, named: list | None = None) -> dict:
    """What the job sees: the allowed part of this environment, the variables the recipe names, its `env`, then `extra`."""
    recipe = recipe or {}
    wanted = {*(recipe.get("pass_env") or []), *(named or [])}
    env = {k: v for k, v in os.environ.items() if k in wanted or allowed(k, v)}
    env.update({k: str(v) for k, v in {**(recipe.get("env") or {}), **(extra or {})}.items()})
    return env


def left_out(recipe: dict | None = None, named: list | None = None) -> list[str]:
    env = build(recipe, named=named)
    return sorted(k for k in os.environ if k not in env and not k.startswith("CLAUDE") and k not in ("_", "OLDPWD", "SHLVL"))


def used(names: list[str], root: Path, most: int = 400) -> list[str]:
    """Those of the names that the project's own code mentions: it probably reads them."""
    if not names:
        return []
    pat, found, seen = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b"), set(), 0
    for at, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", "venv", "site-packages", "build", "dist")]
        for f in files:
            if not f.endswith((".py", ".sh", ".js", ".ts", ".go", ".rs", ".c", ".cc", ".cpp", ".cu", ".java", ".yaml", ".yml", ".toml")) and "." in f:  # no suffix: a Makefile, or a script such as `run`
                continue
            seen += 1
            if seen > most:
                return sorted(found)
            p = Path(at) / f
            try:
                if p.stat().st_size < 1_000_000:
                    found |= set(pat.findall(p.read_text(encoding="utf-8", errors="ignore")))
            except OSError:
                pass
    return sorted(found)


def problems(recipe: dict) -> list[str]:
    errs = []
    names = recipe.get("pass_env")
    if names is not None and not (isinstance(names, list) and all(isinstance(n, str) and re.fullmatch(r"[A-Za-z_]\w*", n) for n in names)):
        errs.append("pass_env must be a list of variable names")
    env = recipe.get("env") or {}
    if any(redact.NAME.search(str(k)) and str(v) and not str(v).isdigit() for k, v in env.items()) or redact.held([recipe.get("command"), env]):
        errs.append("the recipe holds what looks like a password or key, and recipes are stored: leave the value in the shell's environment and name the "
                    "variable in pass_env, such as \"pass_env\": [\"HF_TOKEN\"]")
    return errs


def note(recipe: dict | None, said: str, root: Path) -> str:
    """After a failure: variables of the shell that the job did not get and that may be why."""
    names = left_out(recipe)
    hit = sorted({n for n in names if re.search(rf"\b{re.escape(n)}\b", said)} | set(used(names, root)))
    if not hit and re.search(r"\b(401|403)\b|gated|unauthori[sz]ed|authentication|permission denied", said, re.I):
        hit = [n for n in names if redact.NAME.search(n)]
    return (f"\nNot given to the job, although set in this shell: {', '.join(hit[:12])}. If it needs one, name it in the recipe's pass_env "
            "(perfctl guard and start: --pass-env NAME)") if hit else ""
