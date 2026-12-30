"""Keep passwords, tokens and keys out of what the harness stores (docs/AUDIT.md, F5)."""
from __future__ import annotations

import functools
import os
import re

GONE = "[removed]"
# A variable whose name says that it holds a secret. MAX_TOKENS and TOKENIZERS_PARALLELISM are settings.
NAME = re.compile(r"TOKEN(?!S|IZER)|SECRET|PASSW|PASSPHRASE|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL|_AUTH$|(^|_)KEY$", re.I)
# The real form of each kind of key. The prefix alone is not enough: `hf_generate_benchmark.py` and `sk-learn-pipeline` are names, and perfctl
# reads names back from what it stored.
SHAPED = (r"\b(?:hf_[A-Za-z0-9]{30,}|sk-[a-z0-9]{32,}|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{50,}"
          r"|xox[a-z]-\d{8,}[A-Za-z0-9-]{8,}|AIzaSy[\w-]{33}|(?:AKIA|ASIA)[0-9A-Z]{16}\b|npm_[A-Za-z0-9]{36,}|pypi-AgE[\w-]{40,}|gsk_[A-Za-z0-9]{40,}"
          r"|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{20,})")
# These kinds may hold - and _, so a long name of several words has the same form. What tells them apart is that a key is random.
WORDY = r"\b(?:sk-[\w-]{32,}|glpat-[\w-]{20,}|nvapi-[\w-]{40,})"
KEY_BLOCK = r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
URL_LOGIN = r"(?<=://)([^/\s:@\"']*):([^@/\s\"']+)(?=@)"
CERTAIN = re.compile(rf"({SHAPED})|(?P<wordy>{WORDY})|({KEY_BLOCK})|(?<=\bBearer )(?=\S*\d)[A-Za-z0-9._~+/-]{{16,}}=*", re.S)
LIKELY = re.compile(
    r"((?:[A-Za-z0-9_-]{0,64}(?:token(?!i[sz])|secret|passw(?:or)?d|passwd|api[_-]?key|access[_-]?key|private[_-]?key|credential)[A-Za-z0-9_-]{0,64})[\"']?\s*[=: ]\s*)"
    # "first token must be under 200 ms" is a goal, not a login
    r"(?!(?:must|should|needs?|is|are|was|has|comes?|takes?|arrives?|under|below|within|latency|rate|time|count|and|or|per|in|to|at|of|for|from|on|the|an?)(?:[\s.,;:!?)]|$))"
    # "time per output token 12.9 ms" is a measurement
    r"(?!\(?\d{1,6}(?:[.,]\d+)?\s?(?:[mun\u00b5]?s|seconds?|minutes?|%|\S{1,8}/s)(?![\w]))"
    r"(\"[^\"]*\"|'[^']*'|[^\s\"';&|]+)"
    r"|(\b(?:Bearer|Basic)\s+)([^\s\"']+)"
    r"|(://[^/\s:@]+:)([^@\s]+)(?=@)"
    r"|()(\b(?:hf_|sk-|gh[pousr]_|github_pat_|glpat-|xox[a-z]-|AKIA|AIza)[A-Za-z0-9_-]{6,})", re.I)


def _random(text: str) -> bool:
    """Characters drawn at random change between small letter, capital and digit at 6 of 10 steps; words rarely do."""
    kinds = ["a" if c.islower() else "A" if c.isupper() else "0" if c.isdigit() else "-" for c in text]
    steps = [x != y for x, y in zip(kinds, kinds[1:]) if "-" not in (x, y)]
    run = re.search(r"(?=[A-Za-z]*\d)(?=[a-z\d]*[A-Z])(?=[A-Z\d]*[a-z])[A-Za-z\d]{20,}", text)  # no word is this long and mixed
    return sum(steps) > 0.3 * len(steps) or bool(run)


def _certain(mm: re.Match) -> str:
    return mm.group() if mm.group("wordy") and not _random(mm.group().split("-", 1)[-1]) else GONE


def is_secret(name: str, value: str = "") -> bool:
    return bool(NAME.search(name) or CERTAIN.sub(_certain, value) != value or re.search(URL_LOGIN, value))


@functools.lru_cache(maxsize=1)
def _known() -> re.Pattern | None:
    """The values of the secrets in this process's own environment, wherever they turn up."""
    try:
        here = os.getcwd()
    except OSError:
        here = ""
    values = {v for k, v in os.environ.items() if NAME.search(k) and len(v) >= 12 and not v.startswith("/") and v not in here}
    return re.compile("|".join(re.escape(v) for v in sorted(values, key=len, reverse=True))) if values else None


def clean(text: str) -> str:
    """Remove what certainly is a secret. Safe for any stored text: names, numbers and paths stay."""
    known = _known()
    if known:
        text = known.sub(GONE, text)
    return re.sub(URL_LOGIN, rf"\1:{GONE}", CERTAIN.sub(_certain, text))


def likely(text: str) -> str:
    """Also remove what only looks like one (`--password x`): for the log of refused commands, where a word too many does not hurt."""
    return LIKELY.sub(lambda mm: next(g for g in mm.groups()[::2] if g is not None) + GONE, clean(text))


def _names_a_file(text: str) -> bool:
    """A name that perfctl finds again must stay as it is, also when a secret's value happens to be part of it."""
    try:
        return len(text) < 4096 and "\n" not in text and os.path.lexists(text)
    except (OSError, ValueError):
        return False


def deep(x):
    """A JSON value with every text in it cleaned."""
    if isinstance(x, str):
        new = clean(x)
        return x if new != x and _names_a_file(x) else new
    if isinstance(x, dict):
        return {k: deep(v) for k, v in x.items()}
    return [deep(v) for v in x] if isinstance(x, (list, tuple)) else x


SETTING = re.compile(r"""^\s*(?:export\s+)?["']?([A-Za-z_][\w.-]*)["']?\s*[:=]\s*(["']?)([^\s"'#,;]{6,})""", re.M)
SECRET_FILES = re.compile(r"^(id_(rsa|dsa|ecdsa|ed25519)|credentials(\..*)?|secrets?(\..*)?|\.netrc|\.npmrc|\.pypirc|\.htpasswd|.*\.(pem|key|p12|pfx|jks))$", re.I)


def secret_text(text: str, code: bool = False) -> bool:
    """Does a file's text hold a password or key? In code only a quoted value counts: `token = next(lexer)` is none."""
    return held(text) or any(NAME.search(k) and (q or not code) and not v.replace(".", "").isdigit() for k, q, v in SETTING.findall(text))


def secret_file(path) -> bool:
    if SECRET_FILES.match(path.name):
        return True
    try:
        return path.is_file() and path.stat().st_size < 2**20 and secret_text(path.read_text(errors="replace"), path.suffix not in CONFIG)
    except OSError:
        return True


CONFIG = {"", ".env", ".ini", ".cfg", ".conf", ".toml", ".yaml", ".yml", ".json", ".properties"}


def held(x) -> bool:
    return deep(x) != (list(x) if isinstance(x, tuple) else x)
