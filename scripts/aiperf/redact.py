"""Keep passwords, tokens and keys out of what the harness stores (docs/AUDIT.md, F5)."""
from __future__ import annotations

import functools
import os
import re

GONE = "[removed]"
# A variable whose name says that it holds a secret. MAX_TOKENS and TOKENIZERS_PARALLELISM are settings.
NAME = re.compile(r"TOKEN(?!S|IZER)|SECRET|PASSW|PASSPHRASE|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL|_AUTH$|(^|_)KEY$", re.I)
SHAPED = r"\b(?:hf_|sk-|gh[pousr]_|github_pat_|glpat-|xox[a-z]-|AKIA|AIza|npm_|pypi-)[A-Za-z0-9_-]{12,}"
KEY_BLOCK = r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
URL_LOGIN = r"(?<=://)([^/\s:@\"']*):([^@/\s\"']+)(?=@)"
CERTAIN = re.compile(rf"({SHAPED})|({KEY_BLOCK})|(?<=\bBearer )[A-Za-z0-9._~+/-]{{16,}}=*", re.S)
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
    values = {v for k, v in os.environ.items() if NAME.search(k) and len(v) >= 12 and not v.startswith("/")}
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


def deep(x):
    """A JSON value with every text in it cleaned."""
    if isinstance(x, str):
        return clean(x)
    if isinstance(x, dict):
        return {k: deep(v) for k, v in x.items()}
    return [deep(v) for v in x] if isinstance(x, (list, tuple)) else x


def held(x) -> bool:
    return deep(x) != (list(x) if isinstance(x, tuple) else x)
