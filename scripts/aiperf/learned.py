"""A mistake that keeps coming back becomes a hook rule, once a person approves it (an idea from ecc's /hookify).

`perfctl rules propose` reads the mission's records: shell commands that the hooks refused, and (with the flag tool_log)
commands that failed, and proposes a rule for a command start seen three times or more. A proposal is only written down
(`.perf/approvals/rule-proposals.json`, written by perfctl alone). `perfctl rule-approve ID --by NAME` is human-only, like
`confirm-slo`, and copies it into `.perf/approvals/rules.json` with the rows that caused it. With the flag `learned_rules`
on, `pre_bash` refuses a command that an approved rule matches, and names the rule and its evidence. Off by default.
"""
from __future__ import annotations

import re
import shlex

from .state import Mission, now_iso, read_json, stable_hash, write_json

MIN_REPEATS = 3
NEVER = {"perfctl", "perfctl.py", "python", "python3", "cd", "ls", "cat", "echo", "git", "bash", "sh"}  # too broad to stop alone


def _head(cmd: str) -> list[str] | None:
    """The program and its first word that is not an option: `pip install -U torch` gives ['pip', 'install']."""
    try:
        toks = shlex.split(cmd.strip().split("&&")[0].split(";")[0].split("|")[0])
    except ValueError:
        return None
    toks = [t for t in toks if "=" not in t or t.startswith("-")]  # VAR=value in front
    if not toks:
        return None
    words = [toks[0].rsplit("/", 1)[-1]] + [t for t in toks[1:] if not t.startswith("-")][:1]
    if len(words) < 2 and words[0] in NEVER:
        return None
    if words[0] in ("python", "python3") and len(toks) > 2 and toks[1] == "-m":
        words = toks[2:4]
    return words if len(words) == 2 else None


def pattern(words: list[str]) -> str:
    return r"(^|[;&|]\s*|\s)(?:\S*/)?" + re.escape(words[0]) + r"\s+(?:-\S+\s+)*" + re.escape(words[1]) + r"(\s|$)"


def _rows(m: Mission):
    for path, kind in ((m.root / "audit.jsonl", "refused"), (m.root / "tools.jsonl", "failed")):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = __import__("json").loads(line)
            except ValueError:
                continue
            if kind == "refused" and r.get("hook") == "pre_bash" and r.get("input"):
                yield kind, r["input"], r.get("reason") or "", r.get("at")
            elif kind == "failed" and r.get("tool") == "Bash" and r.get("error") and r.get("input"):
                yield kind, r["input"], "the command failed", r.get("at")


def propose(m: Mission) -> list[dict]:
    groups: dict = {}
    for kind, cmd, reason, at in _rows(m):
        w = _head(cmd)
        if not w or w[0] in NEVER and w[1] in ("-m", "-c"):
            continue
        groups.setdefault(tuple(w), []).append({"kind": kind, "command": cmd[:300], "reason": reason[:300], "at": at})
    out = []
    for w, ev in sorted(groups.items()):
        if len(ev) < MIN_REPEATS:
            continue
        rule = {"pattern": pattern(list(w)), "says": " ".join(w), "event": "Bash",
                "reason": f"`{' '.join(w)}` was {ev[-1]['kind']} {len(ev)} times in this mission: {ev[-1]['reason'][:200]}",
                "evidence": ev[-5:]}
        rule["id"] = "r-" + stable_hash(rule["pattern"])[:8]
        out.append(rule)
    return out


def proposals_path(m: Mission):
    return m.root / "approvals" / "rule-proposals.json"


def rules_path(m: Mission):
    return m.root / "approvals" / "rules.json"


def write_proposals(m: Mission) -> list[dict]:
    rules = propose(m)
    write_json(proposals_path(m), {"proposed": now_iso(), "rules": rules})
    return rules


def approve(m: Mission, rid: str, by: str) -> dict:
    props = {r["id"]: r for r in (read_json(proposals_path(m)) or {}).get("rules") or []}
    rule = props.get(rid)
    if not rule:
        raise KeyError(rid)
    if not all(re.search(rule["pattern"], e["command"]) for e in rule["evidence"]):
        raise ValueError("the rule does not match its own evidence")
    doc = read_json(rules_path(m)) or {"rules": []}
    doc["rules"] = [r for r in doc["rules"] if r["id"] != rid] + [dict(rule, approved_by=by, approved=now_iso())]
    write_json(rules_path(m), doc)
    return rule


def remove(m: Mission, rid: str) -> bool:
    doc = read_json(rules_path(m)) or {"rules": []}
    kept = [r for r in doc["rules"] if r["id"] != rid]
    if len(kept) == len(doc["rules"]):
        return False
    write_json(rules_path(m), dict(doc, rules=kept))
    return True


def approved(m: Mission) -> list[dict]:
    return (read_json(rules_path(m)) or {}).get("rules") or []


def refusal(cmd: str, m: Mission) -> str | None:
    for r in approved(m):
        if re.search(r["pattern"], cmd):
            ex = (r.get("evidence") or [{}])[-1]
            return (f"aiperf learned rule {r['id']} (approved by {r.get('approved_by')}): {r['reason']}. Last time: `{ex.get('command', '')[:120]}`. "
                    f"Try another way, or ask the user, who can remove it with `perfctl rule-approve {r['id']} --remove --by NAME`")
    return None
