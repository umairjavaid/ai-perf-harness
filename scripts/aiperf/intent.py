"""Recognise a request to make something faster, leaner or cheaper, so the harness can point it at a mission.

The harness is loaded in every session, but a request in plain words used to start no mission: nothing said it applied.
This reads the user's own words only (English), never the project. A wrong yes costs one short note; a wrong no leaves the
request to plain Claude Code. Labelled cases: evals/cases/request.json.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

MEASURE = (r"(latenc(y|ies)|throughput|goodput|performance|perf|speed|bottlenecks?|response[- ]times?|run(ning|[- ])?[- ]?times?(?! error)|execution[- ]time|"
           r"(training|inference|startup|start-up|load(ing)?|build|compile|step|epoch|processing|query|wall[- ]?clock)[- ]times?|"
           r"cold[- ]starts?|ttft|tpot|itl|fps|qps|rps|p(50|9\d|99\.9)|(tokens?|requests?|queries|samples?|images?|rows|steps?)( ?/ ?|[ -]per[ -]| an? )s(ec(ond)?)?|"
           r"(gpu|cpu|tpu|memory|vram|ram)[- ](usage|utili[sz]ation|use|footprint|consumption|time)|(serving|inference|training|gpu|compute|cloud)[- ](cost|bill)s?)")
ACT = (r"(improv\w*|increas\w*|rais(e|ing)|boost\w*|reduc\w*|lower(ing)?|cut(ting)?|decreas\w*|minimi[sz]\w*|maximi[sz]\w*|optimi[sz](e|es|ing)|"
       r"tun(e|ing)|halv(e|ing)|doubl(e|ing)|accelerat\w*|bring(ing)? down|shav(e|ing)|squeez\w*|better|more|poor|bad|terrible|less|higher|investigat\w*|"
       r"diagnos\w*|profil(e|ing)|get)")
GAP = r"[^.!?\n]{0,60}?"

ASKS = [re.compile(p, re.I) for p in (
    rf"\b{ACT}\b{GAP}\b{MEASURE}\b",
    rf"\b{MEASURE}\b\s+(is|are|was|has|have|got|gets|seems?|looks?|went|dropped|regressed|problems?|issues?|regression|tuning|optimi[sz]ation)\b",
    r"\b(faster|sluggish|laggy|slowness|slowdown)\b",
    r"\bspeed(s|ing)?[ -]?(\w+ ){0,4}?up\b",
    r"\b(slow|slower|slowly|slowed|slows)\b",
    rf"\b{MEASURE}\b[^.!?\n]{{0,20}}\b(down|up|under|below)\b",
    r"\b(takes?|taking|took|runs?|running|lasts?|needs?|finish(es)?)\b[^.!?\n]{0,40}\b(too long|so long|forever|ages|\d[\d.,]*\s*(ms|milliseconds?|s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|days?))\b",
    r"\bus(es|ing|ed?)\b[^.!?\n]{0,20}(\d+ ?(%|percent)|too much|so much|half|most|all)[^.!?\n]{0,20}\b(gpu|cpu|tpu|v?ram|memory|cores?)\b",
    r"\b(as fast as|quick(er|est)|fastest|in half the time|half as long|times? out (under|at|during)|scal(e|es|ing) (badly|poorly))\b",
    r"\bmake (it|this|that|them|everything)\b[^.!?\n]{0,20}\b(quick|fast)\b(?! (path|mode))",
    r"\b(inefficient|unresponsive|hogs?|hogging|fewer resources|out of (this|the|our|my) (gpu|cpu|tpu|hardware|machine|box))\b",
    r"\b(\d+ ?x|\d+ times|twice|double|more) (the |as much |as many )?(traffic|load|users|requests|throughput)\b",
    r"\b(reduc|cut|shorten|lower|decreas)\w*\b[^.!?\n]{0,20}\btime\b|(?<!fine-)(?<!fine )\btune (?!in\b)",
    r"\b(can'?t|cannot|can not|doesn'?t|does not|won'?t|struggl\w+ to|fail\w* to) (keep up|scale|handle (the |more |this |our )?(load|traffic))\b",
    r"\b(gpu|cpu|tpu|accelerator)s?\b[^.!?\n]{0,40}\b(idle|idling|starv\w+|under-?utili[sz]ed|(only|just|at|around) \d+ ?(%|percent))",
    r"\b(make|making|get|run|serve|train)\b[^.!?\n]{0,50}\b(cheaper|more efficient(ly)?|less memory)\b",
    r"\b(OOM(s|ed|ing|[- ]?kill(ed|s|er)?)?|out[- ]of[- ](v?ram|memory)|memory leaks?|(eat|chew|burn|hog)(s|ing)?( up| through)? [^.!?\n]{0,15}\b(v?ram|memory|cpu|gpu)s?)\b",
    r"\b(training|inference|jobs?|runs?|workers?|servers?|pipelines?|models?|steps?|scripts?|process(es)?|programs?)\b[^.!?\n]{0,20}\b(hangs?|hanging|freez(es|ing)|deadlock(s|ed)?)\b(?! off)",
    rf"\b{ACT}\b[^.!?\n]{{0,30}}\b(aws|gcp|azure|cloud|compute|gpu|infra\w*|hosting|servers?|runpod|lambda)\b[^.!?\n]{{0,15}}\b(bills?|costs?|spend(ing)?)\b",
    r"\b(no longer|doesn'?t|does not|don'?t|never|won'?t|can'?t|cannot|not)\b[^.!?\n]{0,15}\bfinish(es|ed|ing)?\b[^.!?\n]{0,15}\b(overnight|in time|on time|by (the )?morning|before)\b",
    r"\b(jobs?|exports?|imports?|quer(y|ies)|builds?|scripts?|reports?|programs?|pages?|apps?|syncs?|pipelines?|training)\b (is |are |just |really |always )?(drags?|dragging|crawls?|crawling)\b(?! (and|the|through|over|files?|an?|to|into)\b)",
    r"\b(for|improv\w+|better|more) efficiency\b|\b(loads?|pages?|apps?|start-?up)\b (\w+ )?feels? (\w+ )?heavy\b",
    r"\b(serve|deploy|host|run)\b[^.!?\n]{0,30}\b(llama|qwen|mistral|mixtral|gemma|deepseek|llms?|\d+ ?b)\b[^.!?\n]{0,30}\b(on|with) [^.!?\n]{0,20}\b(box|gpus?|machine|server|laptop|node|hardware)\b",
    r"\boptimi[sz]e\b(?![^.!?\n]{0,40}\b(readab|clarity|seo|search engines?|maintainab|wording|copy)\w*)",
)]
# Words that look like a request for speed and are not one.
NOT_SPEED = re.compile(r"\bslow(ing)? (down )?(motion|cooker|tests? marker|query log)\b|(^|[.!?]\s*)(please )?slow down\b|"
                       r"\bmark\w*\b[^.!?\n]{0,30}\bslow\b|\bspeed(ing)? (limit|ticket|dial)\w*|\bperformance (review|art|appraisal)s?\b|"
                       r"\b(user|public|profile) profiles?\b|\bprofile (page|picture|photo|settings|form|screen)s?\b", re.I)
CODE = re.compile(r"```.*?(```|\Z)|`[^`\n]*`", re.S)


def performance_request(prompt: str) -> bool:
    """True when the user's words ask for speed, memory or cost of a running system. Quoted code does not count."""
    text = NOT_SPEED.sub(" ", CODE.sub(" ", prompt or ""))
    return any(p.search(text) for p in ASKS)


def front_door(root: Path) -> tuple[str, Path]:
    """(skill name, file) of /perf: a plugin prefixes its commands, a manual install keeps them beside the runtime."""
    if root.parent.name == ".claude":
        return "perf", root.parent / "commands" / "perf.md"
    return "aiperf:perf", root / "commands" / "perf.md"


def note(root: Path) -> str:
    skill, path = front_door(root)
    return (f"[aiperf] This reads as a performance request, and no performance mission is open in this project. If the user wants something "
            f"made faster, leaner or cheaper, your first action is the Skill tool with skill \"{skill}\" and the user's request as args "
            f"(or read {path} and follow it). It opens the mission: a goal the user confirms, a measured baseline and a profile. "
            "Do that before you edit the project, however obvious the fix looks. "
            "Skip it only if the user asked not to use the harness or is not asking for a performance change.")


def _marker(session_id: str) -> Path:
    base = Path(os.environ.get("AIPERF_MEMORY_DIR") or Path.home() / ".aiperf")
    return base / "pending" / hashlib.sha256(session_id.encode()).hexdigest()[:16]


def remember(session_id: str | None) -> None:
    """Flag `mission_gate`: note that this session was asked for performance work, for the first-edit stop."""
    if session_id:
        try:
            _marker(session_id).parent.mkdir(parents=True, exist_ok=True)
            _marker(session_id).touch()
        except OSError:
            pass


def take(session_id: str | None) -> bool:
    """True once per remembered request: the first edit is stopped, the next one is not."""
    try:
        _marker(session_id or "").unlink()
        return True
    except OSError:
        return False
