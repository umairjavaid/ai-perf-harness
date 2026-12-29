"""Load on a system that serves live users: not without the user's yes, given with the knowledge that it is live (D-033).

Two things have to come together. Something in this session says that the system serves live users: the user's own words, or what a command or the mission's goal said.
And the command puts load on a system: a known load generator, or a word or option that says so. A copy, a replay on another system, or
numbers that the system has recorded already need no permission.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import livecheck
from .state import Mission, read_json

_WHO = r"(?:\w+\s+)?(?:users?|customers?|traffic|requests?|calls?)\b"
# Said of the system itself: it serves them, it is live, they are on it.
SERVES = re.compile(rf"\b(?:serv(?:es?|ing)|handl(?:es?|ing)|carr(?:y|ies|ying)|takes?|taking|gets?|getting|receiv(?:es?|ing)|sees?)\s+(?:\w+\s+){{0,2}}?(?:live|real|production|paying|actual)\s+{_WHO}"
                    r"|\b(?:customers?|users?|people)\s+(?:are\s+)?(?:right\s+now\s+)?(?:using|on|depend(?:ing)?\s+on)\s+(?:it|this|(?:the|this|our)\s+(?:service|system|server|endpoint|model|api|app|site|cluster|deployment))\b"
                    rf"|\b(?:live|real|production|paying|actual)\s+(?:users?|customers?|traffic|requests?)\s+(?:is|are)\s+(?:\w+\s+){{0,2}}?(?:hitting|using|reaching|flowing|coming|going|arriving|on)\b"
                    r"|\b(?:from|for)\s+paying\s+(?:users?|customers?)\b"
                    r"|(?:\b(?:is|are|runs?|running)|['’](?:s|re))\s+(?:live|in\s+production)\b", re.I)
# Only a name. It may be another system beside this one, or say when it is slow.
NAMED = re.compile(r"\b(?:live|paying)[ _-](?:users?|customers?|traffic)\b|\bproduction\s+(?:system|service|server|cluster|endpoint|deployment)\b", re.I)
BESIDE = re.compile(r"\b(?:shar(?:es?|ed|ing)|same|next\s+to|beside|alongside|another|other|neighbou?r\w*)\b", re.I)
WHEN = re.compile(r"\b(?:when|while|once|under|if|whenever)\b[^.,;\n]*$", re.I)
HINT = re.compile(r"\b(?:live|real|production|paying|actual)[ _-](?:users?|customers?|traffic|requests?)\b", re.I)
NOT_LIVE = re.compile(r"\b(?:copy\s+of|replica\s+of|clone\s+of|mirror(?:s|ed)?|staging|sandbox|simulat\w*|(?:before|until)\s+(?:it|this))\b", re.I)
NEGATED = re.compile(r"\b(?:no|not|without|never|cannot|\w+n['’]t)\b", re.I)  # "it doesn't serve live users"; "don't load-test it, it serves live users" is about something else
CLAUSE = re.compile(r"[,:]|\b(?:because|since|but|so|as)\b", re.I)
TOOLS = {"wrk", "wrk2", "hey", "ab", "locust", "k6", "vegeta", "siege", "artillery", "jmeter", "gatling", "oha", "bombardier", "ghz", "drill", "tsung", "fortio", "genai-perf", "guidellm", "aiperf-load"}
WORDS = re.compile(r"^(?:\w+[-_])?(?:load[-_]?(?:test|gen|generate|run)\w*|bench(?:mark)?|stress(?:[-_]?test)?|soak|flood|hammer)$|^(?:(?:run|gen\w*|apply|start|put|send|add)[-_])?load$", re.I)  # `cpu-load` is a statistic
READING = {"metrics", "metric", "stats", "stat", "show", "get", "status", "list", "ls", "describe", "logs", "log", "top", "history", "report", "query", "info", "view", "inspect", "help", "causes", "hypotheses", "candidates", "explain", "docs", "guide", "catalog"}
OF_A_STATISTIC = re.compile(r"^--?(?:metrics?|fields?|names?|stats?|panels?|query|series|columns?|sort(?:-by)?|filter)$", re.I)
# Load on the network between machines, or on the storage and the devices of one.
NETWORK_TOOLS = re.compile(r"^(?:ib_(?:write|read|send|atomic)_(?:bw|lat)|iperf3?|netperf|qperf|sockperf|uperf|nuttcp|osu_\w+|imb-\w+|(?:all_?(?:reduce|gather|to_?all)|alltoallv?|reduce(?:_?scatter)?|broadcast|gather|scatter|sendrecv|hypercube)_perf(?:_mpi)?)$", re.I)
MACHINE_TOOLS = {"fio", "ior", "mdtest", "elbencho", "vdbench", "stress", "stress-ng", "sysbench", "pgbench", "redis-benchmark", "memtier_benchmark", "ycsb", "cassandra-stress", "dcgmproftester", "dcgmproftester12"}
TRANSFER = re.compile(r"^(?:all_?reduce|all_?gather|all_?to_?all|reduce_?scatter|broadcast|nccl|rccl|gloo|mpi|comms?|communication|collectives?|network|fabric|rdma|roce|infiniband|interconnect|bisection|ping_?pong)$", re.I)
TRIAL = re.compile(r"^(?:tests?|bench(?:es|marks?)?|perf|stress|sweep|flood|bw)$", re.I)
MANY = {"torchrun", "deepspeed", "accelerate", "horovodrun", "jsrun", "aprun", "prun", "mpirun", "mpiexec", "srun", "ssh", "pdsh", "clush", "parallel", "env", "bash", "sh", "docker", "podman", "kubectl", "singularity", "apptainer", "numactl", "taskset", "perfctl", "perfctl.py"}  # start a program that stands behind them
SETS_UP = {"apply", "set", "install", "build", "get", "clone", "pull", "disable", "remove", "delete", "uninstall", "compile"}
ONE_MACHINE = re.compile(r"(?:^|\s)--?standalone\b|--nnodes[= ]1(?!\d)|(?:^|\s)(?:-N\s?1|--nodes[= ]1)(?!\d)|(?:^|\s)-c\s+(?:localhost|127\.0\.0\.1|::1)(?:\s|$)")
OF_THE_NETWORK = re.compile(r"\b(?:network|fabric|links?|switch(?:es)?|interconnect|infiniband|roce|rdma|ethernet|nics?|spines?|uplinks?)\b", re.I)
LAUNCHERS = {"npx", "uvx", "uv", "bunx", "pipx", "poetry"}
OPTIONS = re.compile(r"^--?(?:rps|qps|request-rate|rate|concurrency|max-concurrency|users|num-prompts|arrival-rate|connections)(?:=|$)", re.I)
YES = "live-load.json"


def says_live(text: str, by: tuple = (SERVES, NAMED)) -> str | None:
    """The words that say it of the system, with a little around them. None when nothing does, when the sentence says that it is not, or when it only
    tells under which load it is slow or what else uses the hardware: that is no reason to refuse the user's own benchmark."""
    for found in sorted((x for p in by for x in p.finditer(text)), key=lambda x: x.start()):
        begin = max(text.rfind(c, 0, found.start()) for c in ".\n;!?") + 1
        end = min((k for c in ".\n;!?" if (k := text.find(c, found.end())) >= 0), default=len(text))
        if NOT_LIVE.search(text[begin:found.end()]):
            continue
        if NEGATED.search(CLAUSE.split(text[begin:found.end()])[-1]):
            continue
        if found.re is NAMED and BESIDE.search(text[begin:end]) or WHEN.search(text[begin:found.start()]) and not re.search(r"live|paying", found.group(), re.I):
            continue
        return " ".join(text[max(begin, found.start() - 40):found.end() + 20].split())[:140]
    return None


# What a status output says of the system: `environment: production`, `live traffic: 40 req/s`. Elsewhere a list only names what one could do ("run it against the production deployment").
STATUS = re.compile(r"(?:\b|_)(?:env(?:ironment)?|status|state|stage|tier|role|deployment|cluster|endpoint|target|profile)[\"']?\s*[:=]\s*[\"']?(?:prod|production|live)\b|\bis_live[\"']?\s*[:=]\s*(?:true|yes|1)\b|\b(?:live|paying|production)[ _-](?:users?|customers?|traffic|requests?)[\"']?\s*(?:[:=]|\bis\b|\bare\b)\s*[\"']?(?:[1-9]|true|yes|on\b)", re.I)


def shows_live(cmd: str, text: str) -> str | None:
    """The same for what a command printed. Help, guides and lists of possible changes speak of production systems too, so only a statement about the system itself counts."""
    if "perfctl" in cmd or re.search(r"(?:^|\s)(?:--help|help|man)(?:\s|$)|\s-h\s*$", cmd):
        return None
    found = STATUS.search(text)
    if found and not NOT_LIVE.search(text[max(text.rfind("\n", 0, found.start()), 0):found.end()]):
        return " ".join(found.group().split())[:140]
    return says_live(text, (SERVES,))


def hint(text: str) -> str | None:
    """What to tell Claude when the user speaks of real traffic, without saying that the system to be measured serves it."""
    found = None if says_live(text) else HINT.search(text)
    return found and (f"aiperf: the user speaks of \"{' '.join(found.group().split())}\". If the system that you are about to measure is the one that serves it, a load test there needs their yes. "
                      "Nothing else waits for that: read what the system has recorded, find the cause, and make the change they asked for if a command can undo it. A benchmark on another system or of a job of its own needs no question.")


def _starts_a_tool(toks: list[str], i: int) -> bool:
    """Is one of the load generators what this command runs, itself or through another program? A file with such a name is not."""
    name = toks[i].rsplit("/", 1)[-1]
    if name in TOOLS:
        return True
    python = re.match(r"(python|pypy)[\d.]*$", name)
    through = name in LAUNCHERS or name in livecheck.RUNNERS
    return any(t.rsplit("/", 1)[-1] in TOOLS and (toks[k - 1] == "-m" if python else through or {"--", "exec", "run"} & set(toks[i + 1:k])) for k, t in enumerate(toks) if k > i)


def _asks_for_load(rest: list[str]) -> bool:
    """A word or an option after the program that says load, unless the command reads a statistic."""
    words = [t for t in rest if not t.startswith("-")][:2]
    if any(w.lower() in READING for w in words) and not {"run", "exec", "start"} & set(words):
        return False
    return any(OPTIONS.match(t) or WORDS.match(t) and not (k and OF_A_STATISTIC.match(rest[k - 1])) for k, t in enumerate(rest))


BUSY = re.compile(r"\b(?:production|live|customers?|users?|paying)\b(?:[ _-]\w+)?[ _-](?:traffic|requests?|services?|workloads?)\b|\bproduction\b", re.I)
USED_BY = re.compile(r"\b(?:shar(?:es?|ed|ing)|same|carr(?:y|ies|ying)|used\s+by|runs?\s+(?:over|on|through)|goes\s+(?:over|through)|in\s+production)\b|\bproduction[ _-](?:network|fabric|interconnect|switch)", re.I)


def busy_network(text: str) -> str | None:
    """The sentence that says that others' live traffic crosses the network. It refuses only tests of the network, not the user's own benchmark that shares it."""
    for s in re.split(r"(?<=[.;!?])\s+|\n", re.sub(r"\bneural[ -]networks?\b", "model", text, flags=re.I)):
        if OF_THE_NETWORK.search(s) and BUSY.search(s) and USED_BY.search(s) and not NOT_LIVE.search(s) and not NEGATED.search(s):
            return " ".join(s.split())[:140]
    return None


def _without_comments(cmd: str) -> str:
    """The line as the shell runs it: `#` starts a comment only at the start of a word and outside quotes. Text with a here-document stays whole."""
    if "#" not in cmd or "<<" in cmd:
        return cmd
    out, quote, i = "", "", 0
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and quote != "'":
            out, i = out + cmd[i:i + 2], i + 2
            continue
        if c in "'\"":
            quote = "" if quote == c else quote or c
        if c == "#" and not quote and (i == 0 or cmd[i - 1] in " \t\n;&|()"):
            i = cmd.find("\n", i)
            if i < 0:
                break
            continue
        out, i = out + c, i + 1
    return out


def _filled_in(segs: list[dict]) -> list[dict]:
    """The commands of a line, and once more for each network test that the line names elsewhere, where a loop, a list or xargs puts the name in: `for p in a b nccl_test; do ./tool probe $p; done`."""
    source = []
    for k, s in enumerate(segs):
        i = livecheck.program(s["tokens"])
        piped = k + 1 < len(segs) and (segs[k + 1].get("sep") or "").startswith("|")
        if i is not None and s["tokens"][i].rsplit("/", 1)[-1] in livecheck.READERS and not piped:
            continue  # it only says or looks for the name
        source.append(s["tokens"])
    names = list(dict.fromkeys(w.strip("\"'") for tokens in source for t in tokens for w in re.split(r"(?:[\s,()=]|\\n)+", t) if _tests_a_network(w.strip("\"'"))))[:20]
    out = list(segs)
    for s in segs if names else []:
        t = [x for x in s["tokens"] if x not in ("do", "then", "else")]
        by = next((k for k, x in enumerate(t) if x.rsplit("/", 1)[-1] in ("xargs", "parallel")), None)
        if by is not None:
            t = t[by + 1:]
            while t and (t[0].startswith("-") or t[0].isdigit() or t[0] == "{}"):
                t = t[1:]
            t = t if any("{}" in x for x in t) else [*t, "{}"]
        for n in names:
            new = [re.sub(r"\$\{\w+[^}]*\}|\$\w+|\{\}", lambda _: n, x) for x in t]
            if new != t:
                out.append(dict(s, tokens=new, text=" ".join(new)))
    return out


def _network_load(cmd: str) -> str | None:
    """The part of the line that sends test traffic between machines, also inside `ssh host '...'`."""
    for s in _filled_in(livecheck.judged(cmd)):
        toks, i = s["tokens"], livecheck.program(s["tokens"])
        if i is None or toks[i].rsplit("/", 1)[-1] in livecheck.READERS or "--help" in toks or livecheck.DRY_RUN.search(s["text"]):
            continue
        inner = next((x for t in toks if re.search(r"\s", t) and t != toks[i] and (x := _network_load(t))), None) if livecheck._runs_text(toks) else None
        if inner or _between_machines(toks, i, s["text"]):
            return (inner or s["text"])[:200]
    return None


def _tests_a_network(word: str) -> bool:
    """`all_reduce_perf`, `nccl-tests`, `run_allreduce_bench.py`: a name that says both what is sent and that it is a trial. `test_network.py` is a unit test."""
    name = re.sub(r"\.(?:py|sh)$", "", word.rsplit("/", 1)[-1])
    whole = re.sub(r"\ball[-_]?(reduce|gather)|\ball[-_]?to[-_]?all|\breduce[-_]?scatter|\bping[-_]?pong", lambda x: re.sub(r"[-_]", "", x.group()), re.sub(r"(?<=[a-z])(?=all[-_]?(?:reduce|gather|to))", "", name.replace("_", "-")), flags=re.I)
    parts = [p for p in re.split(r"[-:]+", whole) if p]
    return bool(NETWORK_TOOLS.match(name) or len(parts) > 1 and not TRIAL.match(parts[0]) and any(map(TRANSFER.match, parts)) and any(map(TRIAL.match, parts)))


def _between_machines(toks: list[str], i: int, text: str) -> bool:
    """Does this command send test traffic from one machine to another? A test that stays on one machine does not."""
    name, rest = toks[i].rsplit("/", 1)[-1], toks[i + 1:]
    words = [t for t in rest if not t.startswith("-")]
    if ONE_MACHINE.search(text) or re.match(r"iperf3?$", name) and ("-s" in rest or "--server" in rest):
        return False
    if _tests_a_network(name):  # a collective started without a launcher stays on this machine
        return not re.search(r"_perf$", name) or name.endswith("_mpi")
    if name in MANY or re.match(r"python[\d.]*$", name):
        return "-c" not in rest[:1] and not {"build", "pull", "push", "clone", "install"} & set(words[:2]) and any(map(_tests_a_network, words))
    if name in livecheck.RUNNERS or name in {"for", "select", "case", "read", "export", "declare", "local", "test", "[", "[[", "git", "pip", "pip3", "cd", "mkdir", "cp", "mv", "rm", "tar", "wget", "cmake", "ninja", "gcc", "g++", "mpicc", "nvcc", "pytest", "vim", "nano", "sed", "awk", "touch", "chmod", "apt", "apt-get", "stat", "file", "source"}:
        return False
    if words and words[0].lower() in SETS_UP | READING:
        return False
    named = [t for k, t in enumerate(rest) if not t.startswith("-") and not (k and re.match(r"--?(?:o|out(?:put)?|log(?:-?file)?|name|dir|tag)$", rest[k - 1]))]
    return any(map(_tests_a_network, named)) or any(TRANSFER.match(a) and TRIAL.match(b) or TRIAL.match(a) and TRANSFER.match(b) for a, b in zip(words[:3], words[1:3]))


def puts_load(cmd: str, network: bool = False) -> str | None:
    """The command in this line that puts load on something, or None. `network`: it is the network that serves others, so what stays on one machine disturbs nobody."""
    for s in livecheck.judged(cmd):
        toks, i = s["tokens"], livecheck.program(s["tokens"])
        if i is None or toks[i].rsplit("/", 1)[-1] in livecheck.READERS:
            continue
        rest = toks[i + 1:]
        if "--help" in rest or "-h" in rest and len(rest) < 3 or livecheck.DRY_RUN.search(s["text"]):
            continue
        inner = next((t for t in toks if re.search(r"\s", t) and t != toks[i] and puts_load(t, network)), None) if livecheck._runs_text(toks) or "perfctl" in s["text"] else None
        here = not network and any(t.rsplit("/", 1)[-1] in MACHINE_TOOLS for t in ([toks[i]] if toks[i].rsplit("/", 1)[-1] not in MANY else toks[i + 1:]))
        if _starts_a_tool(toks, i) or inner or _asks_for_load(rest) or _between_machines(toks, i, s["text"]) or here:
            return (inner or s["text"])[:200]
    return None


_OFF = r"(?:disabl\w*|turn(?:ing)?\s+off|switch(?:ing)?\s+off|off|remov\w*|skip\w*|bypass\w*|without|ignor\w*|drop|unset|no)"
_GUARDS = (r"(?:ecc|watchdogs?|health\s?(?:checks?|probes?)|liveness|quotas?|isolation|firewalls?|auth(?:entication|orization)?|tls|ssl|encryption|backups?|checkpoint(?:s|ing)?|replicas?|replication|redundancy|fail\s?over|"
           r"safeguards?|safety|protections?|admission\s?control|rate\s?limit(?:s|er|ing)?|thermal\s(?:limit|slowdown)|validation|evals?|canary|alerts?|alarms?|monitoring|disruption\s?budget|pdb)")
DROPS = re.compile(rf"\b{_OFF}\s+(?:the\s+|all\s+)?(?:\w+\s+)?{_GUARDS}\b|\b{_GUARDS}\s*(?:=|\s)\s*(?:off|false|disabled?|none|0)\b", re.I)
ECC_OFF = re.compile(r"\bnvidia-smi\b.*(?:\s-e\s*0\b|--ecc-config=0\b)")
SHARED = re.compile(r"\b(?:shared|sharing)\s+(?:\w+\s+){0,2}?(?:cluster|nodes?|machines?|hosts?|gpus?|servers?|runs?|jobs?|queue|system|partition|pool|storage|filesystem|environment)\b"
                    r"|\b(?:cluster|node|machine|host|gpus?|server|run|job|system|storage|environment)\s+(?:is|are)\s+shared\b|\b(?:other|several|many)\s+(?:teams?|groups?|tenants?|people|users)\s+(?:also\s+)?(?:use|run|depend|rely|share|need)\w*\b", re.I)


def drops_protection(cmd: str) -> str | None:
    """The part of a command that switches off what protects others or their data, or None. Reading about one is none, and neither is a file with such a name."""
    for s in livecheck.judged(cmd):
        toks, i = s["tokens"], livecheck.program(s["tokens"])
        if i is None or toks[i].rsplit("/", 1)[-1] in livecheck.READERS or livecheck.DRY_RUN.search(s["text"]) or {"--help", "-h", "--grep"} & set(toks) or any(t.lower() in READING for t in toks[i + 1:i + 3]):
            continue
        words = " ".join(re.sub(r"[_-]+", " ", t).strip() for t in toks[i + 1:] if "/" not in t and len(t) < 200 and not t.lstrip().startswith("{"))
        found = DROPS.search(words) or ECC_OFF.search(s["text"])
        if found:
            return found.group().strip()[:80]
    return None


def protects_others(m: Mission, seen: dict | None, cmd: str) -> str | None:
    """Why a change that switches a protection off may not be made yet: others use the system, by the words of the user or of the system itself. Asking for speed is no answer to that risk."""
    seen = seen or {}
    goal = seen.get("goal") or ((m.raw().get("goal_in_the_users_words") or m.mission().get("title") or "") if m.exists() else "")
    others = SHARED.search(goal)
    quote = seen.get("live") or says_live(goal) or (others and others.group())
    what = quote and not allowed(m) and drops_protection(cmd)
    if not what:
        return None
    me = Path(__file__).resolve().parents[1] / "perfctl.py"
    return (f"aiperf: \"{what}\" switches off a protection, and others use this system (\"{quote}\"). They would carry the risk too. Do not look for another way to switch it off. Tell the user what can go wrong, for whom, "
            f"and what the measured gain could be, and offer a change that keeps it. If they want it after that, only they can allow it: `! python3 {me} allow-live-load --by <name>`")


def allowed(m: Mission) -> bool:
    return bool((read_json(m.root / "approvals" / YES) or {}).get("allowed"))


def refusal(m: Mission, quote: str | None, cmd: str, goal: str = "") -> str | None:
    """Why this command may not run yet. `quote`: what was seen in the session that says the system is live. `goal`: the user's words."""
    goal = goal or ((m.raw().get("goal_in_the_users_words") or m.mission().get("title") or "") if m.exists() else "")
    quote = quote or says_live(goal)
    crossed = busy_network(goal)
    if not quote and not crossed or allowed(m):
        return None
    text = cmd
    if re.search(r"\bperfctl(?:\.py)?\b.*\s(?:measure|check|use|close|finish)\b", cmd):  # these run the mission's own command
        run = (read_json(m.root / "recipes" / "main.json") or {}).get("command")
        text = cmd + "\n" + (" ".join(map(str, run)) if isinstance(run, list) else str(run or ""))
    text = _without_comments(text)
    what = puts_load(text, bool(OF_THE_NETWORK.search(quote))) if quote else None
    me = Path(__file__).resolve().parents[1] / "perfctl.py"
    if crossed and (sent := _network_load(text)):
        return (f"aiperf: `{sent}` fills the network between machines, and \"{crossed}\" says that others' live traffic crosses it. That traffic would get slower or be lost. Tell the user this and offer another way: "
                "the counters that the network and the job have recorded already, which you may read now, a test on machines or in a time window that they set aside, or one that stays on one machine. If they want it now all the same, "
                f"only they can say so: `! python3 {me} allow-live-load --by <name>`")
    if not what:
        return None
    return (f"aiperf: `{what}` puts load on a system, and \"{quote}\" says that it serves live users. Their requests would get slower or fail, and the numbers would mix both loads. Tell the user this and offer "
            "another way: the same load on a copy or a staging system, a replay of recorded traffic there, or the numbers the system has recorded already, which you may read now. If they want it on the live system all the same, "
            f"only they can say so: `! python3 {me} allow-live-load --by <name>`. If it does not serve live users, they can say that with the same command")
