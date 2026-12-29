"""Evidence that an agent did its work, not only that it was asked to (COR-3, F10).

The hooks write one row per lifecycle step to `.perf/delegations.jsonl` (a perfctl-owned, integrity-tracked file):

  requested  PreToolUse(Agent|Task)   the main session asked for the agent (tool_use_id, a hash and size of the prompt)
  launched   PostToolUse(Agent|Task)  the client accepted the call; with Claude Code 2.1.358 this fires when the agent is
                                      launched, before it works (tool_response.status "async_launched"), so it proves nothing
                                      about the result
  started    SubagentStart            the agent began (agent_id, agent_type)
  finished   SubagentStop             the agent ended; its last message is the output (size, hash, a short cleaned excerpt)

Recorded from Claude Code 2.1.358 with a stand-in model (tests/fixtures/hooks/): an agent whose model call failed sent no
SubagentStop at all, and an agent that ended with nothing to say sent one with no last message. So a role counts only when a
`finished` row of that role carries a real answer. Rows written before this change have no `phase`; they are requests.
"""
from __future__ import annotations

import hashlib
import re

PHASES = ("requested", "launched", "started", "finished")
MIN_ANSWER_CHARS = 20  # "Done." is not a finding; any real answer names what was found and where
EXCERPT_CHARS = 300


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


ENTRY = "specialist"  # the one agent that Claude Code lists: its prompt starts with the name of the role (D-039)


def typed(ti: dict, known: set) -> str:
    """The agent that a call of the Agent tool is for: its type, or the role that the prompt of the one listed agent starts with."""
    st = str(ti.get("subagent_type") or "")
    if st not in (ENTRY, f"aiperf:{ENTRY}"):
        return st
    first = next((w for w in re.findall(r"[a-z][a-z-]*[a-z]", re.sub(r"aiperf:", " ", str(ti.get("prompt") or "")[:400]).lower()) if w in known), None)
    return f"aiperf:{first}" if first else st


def of_agent(rows: list[dict], agent_type: str, agent_id: str | None) -> str:
    """The same for an event that knows only the agent's id: what its launch said."""
    if agent_type not in (ENTRY, f"aiperf:{ENTRY}"):
        return agent_type
    return next((r["subagent_type"] for r in reversed(rows) if r.get("phase") == "launched" and agent_id and r.get("agent_id") == agent_id), agent_type)


def role_of(agent_type: str, known: set) -> str | None:
    """The aiperf role an agent type stands for. Another plugin's agent of the same name is not ours (F10)."""
    t = str(agent_type or "").strip()
    if t.startswith("aiperf:"):
        return t.split(":", 1)[1] or None
    if ":" in t:
        return None
    return t if t in known or t == ENTRY else None


def answer_of(text) -> str:
    return text.strip() if isinstance(text, str) else ""


def valid(row: dict) -> bool:
    return row.get("phase") == "finished" and int(row.get("answer_chars") or 0) >= MIN_ANSWER_CHARS


def window(rows: list[dict], since) -> list[dict]:
    """Rows recorded after the last final verdict. `since` is (judged_at, judged_ns) from since_last_verdict, or a time string.
    In nanoseconds when both sides have them; else by the whole second, strictly, because work recorded in the second of the
    verdict may belong to it (an agent that finishes in that second is then asked for again)."""
    at, ns = (since, None) if isinstance(since, str) else since
    if not at:
        return list(rows)
    return [r for r in rows if (r["at_ns"] > ns if ns and isinstance(r.get("at_ns"), int) else str(r.get("at", "")) > at)]


def legacy_only(rows: list[dict]) -> bool:
    """Every row comes from the hook before this change: requests, with no lifecycle at all."""
    return bool(rows) and not any("phase" in r for r in rows)


def state(rows: list[dict], role: str, known: set) -> dict:
    """What the record shows for one role: counts per phase, and how many finished with an answer."""
    mine = [r for r in rows if role_of(r.get("subagent_type") or r.get("agent_type") or "", known) == role]
    count = {p: sum(1 for r in mine if r.get("phase", "requested") == p) for p in PHASES}
    return dict(count, answered=sum(1 for r in mine if valid(r)), empty=sum(1 for r in mine if r.get("phase") == "finished" and not valid(r)))


def why_missing(s: dict) -> str:
    if s["answered"]:
        return ""
    if s["empty"]:
        return f"finished {s['empty']} time(s) without an answer of {MIN_ANSWER_CHARS} characters or more"
    if s["started"]:
        return "started and has not finished (still running, failed, or stopped)"
    if s["requested"] or s["launched"]:
        return "was asked for, and the client never reported it starting or finishing"
    return "was not asked for"


def missing(required: list[str], rows: list[dict], since: str, known: set) -> tuple[list[tuple[str, str]], list[str]]:
    """Roles without a finished answer since `since`, each with why; and warnings. Old records still count as requests (legacy)."""
    rows_in = window(rows, since)
    if legacy_only(rows):
        done = {role_of(r.get("subagent_type", ""), known) for r in rows_in}
        gone = [(r, "was not asked for") for r in required if r not in done]
        warn = ["delegations were recorded by the hook before agent completion was tracked: they show that an agent was asked for, "
                "not that it finished or answered"] if not gone else []
        return gone, warn
    out = []
    for r in required:
        why = why_missing(state(rows_in, r, known))
        if why:
            out.append((r, why))
    return out, []


def duplicate(rows: list[dict], since: str, subagent_type: str, prompt_sha: str, known: set, measured: str = "") -> dict | None:
    """The answer that this very request (same agent, same prompt) already got since `since` and after the last measurement at `measured`.

    A request is tied to its answer by the ids of the client: tool_use_id from the request to the launch, agent_id from the launch to the finish.
    The rows may come in any order. Without such a tie nobody knows which question an answer belongs to, so nothing is a duplicate."""
    role = role_of(subagent_type, known)
    if not role or not prompt_sha:
        return None
    rows_in = window(rows, since)
    asked = {r.get("tool_use_id") for r in rows_in if r.get("phase") == "requested" and r.get("prompt_sha") == prompt_sha
             and role_of(r.get("subagent_type", ""), known) == role} - {None}
    agents = {r.get("agent_id") for r in rows_in if r.get("phase") == "launched" and r.get("tool_use_id") in asked} - {None}
    return next((r for r in rows_in if valid(r) and r.get("agent_id") in agents and role_of(r.get("agent_type", ""), known) == role
                 and str(r.get("at", "")) > measured), None)


def last_measured(m) -> str:
    """When something was last measured or voided: from then on the same question can have another answer."""
    return max([str(r.get("at") or "") for r in [*m.captures(), *m.voids()]], default="")


def summary(rows: list[dict], since: str, known: set) -> dict:
    """Per role: requests, finishes, answers, empty answers, repeated identical requests, and the characters in and out
    (a proxy for tokens: the client reports no token counts to hooks)."""
    out: dict = {}
    seen: dict = {}
    for r in window(rows, since):
        role = role_of(r.get("subagent_type") or r.get("agent_type") or "", known)
        if not role:
            continue
        s = out.setdefault(role, {"requested": 0, "finished": 0, "answered": 0, "empty": 0, "repeated_requests": 0,
                                  "prompt_chars": 0, "answer_chars": 0})
        ph = r.get("phase", "requested")
        if ph == "requested":
            s["requested"] += 1
            s["prompt_chars"] += int(r.get("prompt_chars") or 0)
            key = (role, r.get("prompt_sha"))
            if r.get("prompt_sha") and key in seen:
                s["repeated_requests"] += 1
            seen[key] = True
        elif ph == "finished":
            s["finished"] += 1
            s["answer_chars"] += int(r.get("answer_chars") or 0)
            s["answered" if valid(r) else "empty"] += 1
    return out


def since_last_verdict(m) -> tuple:
    """When the last final verdict was judged, as (time string, nanoseconds or None): the work for the next one is what counts.
    ("", None) before the first."""
    from .state import read_json
    prev = [v for v in (read_json(p) for p in sorted((m.root / "verdicts").glob("*.json"))) if isinstance(v, dict)]
    final = [v for v in prev if v.get("verdict") in ("accept", "reject")]
    if not final:
        return ("", None)
    last = max(final, key=lambda v: (str(v.get("judged_at", "")), v.get("judged_ns") or 0))
    ns = last.get("judged_ns")
    return (str(last.get("judged_at", "")), ns if isinstance(ns, int) else None)


def now_ns() -> int:
    import time
    return time.time_ns()
