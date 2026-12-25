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
SHAPED = (r"\b(?:hf_[A-Za-z0-9]{30,}|sk-[a-z0-9]{32,}|sk-(?=[\w-]*\d)(?=[\w-]*[A-Z])[\w-]{32,}|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{36,}"
          r"|glpat-(?=[\w-]*\d)[\w-]{20,}|xox[a-z]-\d[A-Za-z0-9-]{12,}|(?:AKIA|ASIA)[0-9A-Z]{16}\b|AIza[\w-]{35}|npm_[A-Za-z0-9]{36,}|pypi-AgE[\w-]{40,})")
KEY_BLOCK = r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
URL_LOGIN = r"(?<=://)([^/\s:@\"']*):([^@/\s\"']+)(?=@)"
CERTAIN = re.compile(rf"({SHAPED})|({KEY_BLOCK})|(?<=\bBearer )(?=\S*\d)[A-Za-z0-9._~+/-]{{16,}}=*", re.S)
LIKELY = re.compile(
    r"((?:[A-Za-z0-9_-]*(?:token|secret|passw(?:or)?d|passwd|api[_-]?key|access[_-]?key|private[_-]?key|credential)[A-Za-z0-9_-]*)[\"']?\s*[=: ]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s\"';&|]+)"
    r"|(\b(?:Bearer|Basic)\s+)([^\s\"']+)"
    r"|(://[^/\s:@]+:)([^@\s]+)(?=@)"
    r"|()(\b(?:hf_|sk-|gh[pousr]_|github_pat_|glpat-|xox[a-z]-|AKIA|AIza)[A-Za-z0-9_-]{6,})", re.I)


def is_secret(name: str, value: str = "") -> bool:
    return bool(NAME.search(name) or CERTAIN.search(value) or re.search(URL_LOGIN, value))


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
    return re.sub(URL_LOGIN, rf"\1:{GONE}", CERTAIN.sub(GONE, text))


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


def held(x) -> bool:
    return deep(x) != (list(x) if isinstance(x, tuple) else x)
