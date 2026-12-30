"""Mission state kept in a .perf/ directory inside the project being optimized."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

from . import integrity, redact
from .integrity import Damaged  # noqa: F401

DEFAULT_THRESHOLDS = {
    "max_noise_pct": 3.0,          # refuse a baseline noisier than this (design: noise under ~2-3%)
    "noise_multiple": 2.0,         # accept bar: median gain > noise_multiple x noise
    "min_effect_pct": 1.0,         # floor on the accept bar when noise is ~0
    "mechanism_min_fraction": 0.5, # mechanism must move >= this share of its predicted move
    "diminishing_pct": 3.0,        # stop when the best remaining ceiling, or last 3 gains, are below this
    "attempt_limit": 3,            # rejected fixes per bottleneck before it is parked
    "speed_of_light_pct": 10.0,    # stop when the dominant cost is within this % of its ceiling
    "min_attributed_share": 0.90,  # profiling must explain this share of step time
    "max_voids_per_iteration": 2,  # voided verdicts allowed on one iteration before the mission stops and asks the user
    "min_trials": 5,               # trials required for a baseline or a before/after run
    "target_confirmations": 1,     # extra confirming runs that must also meet the target before target_met fires
    "effort_low_ceiling_pct": 10.0,  # below this Amdahl ceiling, perfctl next suggests one specialist
    "effort_high_ceiling_pct": 30.0, # from this ceiling up, or after a reject, it suggests the full team
    # Roles that must have run as separate agents (logged by the pre_agent hook) since the previous
    # verdict before a new verdict is accepted. Set to [] to judge runs made outside Claude Code.
    "required_delegations": ["profiling-triage", "diagnosis", "optimization-planner", "verification"],
}

# Thresholds where a higher (+1) or lower (-1) value than the default demands less evidence.
LOOSER = {"max_noise_pct": 1, "attempt_limit": 1, "noise_multiple": -1, "min_effect_pct": -1, "mechanism_min_fraction": -1,
          "min_trials": -1, "target_confirmations": -1}

CONTEXT_KEYS = ["hardware", "driver", "cuda", "nccl", "framework", "engine", "model", "workload"]

SUBDIRS = ["inventory", "recipes", "runs", "breakdowns", "work-orders", "proposals", "contracts", "verdicts", "approvals", "reports", "profiles", "sweeps",
           "approval-requests"]


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


MISSION_NOTE = ".aiperf-mission"


RECORD = ("mission.json", "status.jsonl", "trace", "history", "approvals", "declined")  # what makes a .perf folder more than a place for files


def perf_dir(start: str | os.PathLike | None = None) -> Path:
    env = os.environ.get("PERF_DIR")
    if env:
        return Path(env)
    base = Path(start or os.getcwd()).resolve()
    empty = None
    for p in [base, *base.parents]:
        if (p / ".perf").is_dir():
            if any((p / ".perf" / x).exists() for x in RECORD):
                return p / ".perf"
            empty = empty or p / ".perf"  # a folder that a command made for its profiles hides no record above it
        if p.name.startswith("aiperf-best-"):  # the best version's copy, made by snapshot.best_copy: its mission is the project's
            try:
                note = p / MISSION_NOTE
                home = Path(note.read_text().strip())
                if note.stat().st_uid == os.getuid() and home.name == ".perf" and home.is_dir():
                    return home
            except (OSError, AttributeError):
                pass
    return empty or base / ".perf"


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except ValueError as e:
        raise Damaged(path, None, e) from e


def write_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with integrity.guarded(path):
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(redact.deep(data), f, indent=2, sort_keys=False)
            f.write("\n")
        os.replace(tmp, path)


def read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for i, line in enumerate(f, start=1):
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError as e:
                        raise Damaged(path, i, e) from e
    except FileNotFoundError:
        pass
    except UnicodeDecodeError as e:
        raise Damaged(path, None, e) from e
    return out


def append_jsonl(path: Path, row: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with integrity.guarded(path):
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(redact.deep(row), sort_keys=False) + "\n")


def stable_hash(obj: Any) -> str:
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


def recipe_hash(recipe: dict, recipe_path: Path | None = None) -> str:
    """Hash of the recipe JSON plus the contents of every file it lists in `hash_files`.

    List wrappers and helper scripts the command depends on (not the code under test, which is
    the variable the contract changes).
    """
    files = {}
    base = recipe_path.parent if recipe_path else Path.cwd()
    for f in recipe.get("hash_files") or []:
        fp = Path(f) if Path(f).is_absolute() else base / f
        try:
            files[f] = hashlib.sha256(fp.read_bytes()).hexdigest()
        except FileNotFoundError:
            files[f] = "MISSING"
    return stable_hash({"recipe": recipe, "files": files} if files else recipe)


def confirmed_hash(mission: dict) -> str:
    """Hash of what the user confirms: the SLO, guards, budget, constraints and thresholds.

    perfctl fills slo.target from target_ratio_to_baseline when the baseline is set, so a ratio
    target is hashed without the derived number.
    """
    slo = dict(mission.get("slo") or {})
    if slo.get("target_ratio_to_baseline") is not None:
        slo.pop("target", None)
    th = dict(DEFAULT_THRESHOLDS)
    th.update(mission.get("thresholds") or {})
    d = {"slo": slo, "guards": mission.get("guards") or [], "budget": mission.get("budget") or {},
         "constraints": mission.get("constraints") or {}, "thresholds": th}
    if mission.get("mode") not in (None, "full"):
        d["mode"] = mission["mode"]  # quick mode asks for fewer separate agents, so the user confirms it too
    return stable_hash(d)


def run_digest(run: dict) -> str:
    """Digest of the measured timings. Mechanism and guard values may be added later by other agents."""
    d = {"recipe_hash": run.get("recipe_hash"), "values": (run.get("outcome") or {}).get("values")}
    if run.get("telemetry"):  # what the guard saw the GPU do is part of the measurement, not something to edit later
        d.update(telemetry=run["telemetry"], device=run.get("device"), **({"device_from": run["device_from"]} if run.get("device_from") else {}))
    if run.get("outputs"):
        d["outputs"] = run["outputs"]
    if run.get("rounds"):
        d["rounds"] = run["rounds"]
    if run.get("looks"):
        d["looks"] = run["looks"]
    if run.get("provenance"):
        d["provenance"] = run["provenance"]
    return stable_hash(d)


def loosened(th: dict) -> list[str]:
    """Thresholds set below the harness defaults. Allowed, but never silent."""
    out = [f"{k}={th[k]} (default {DEFAULT_THRESHOLDS[k]})" for k, sign in LOOSER.items()
           if (float(th[k]) - float(DEFAULT_THRESHOLDS[k])) * sign > 0]
    gone = [r for r in DEFAULT_THRESHOLDS["required_delegations"] if r not in (th.get("required_delegations") or [])]
    if gone:
        out.append("required_delegations without " + ", ".join(gone))
    return out


def count(x, default: int) -> int:
    """A number of things as agents write it: 2, "2" or the list of their names. Anything else is the default."""
    if isinstance(x, (list, tuple, dict)):
        return len(x) or default
    try:
        return int(x) if not isinstance(x, bool) else default
    except (TypeError, ValueError, OverflowError):
        return default


METRIC_NAME = re.compile(r"[A-Za-z_][\w.\-/%]*")


def workload_problems(doc) -> list[str]:
    """Fields of workload.json that the engine reads and that hold something it cannot use."""
    if not isinstance(doc, dict):
        return ["the file must hold one JSON object"]
    errs = [f"`{k}` must be a number or the list of their names, not {doc[k]!r}" for k in ("nodes", "gpus")
            if doc.get(k) is not None and count(doc[k], -1) < 0]
    if doc.get("has") is not None and not isinstance(doc["has"], list):
        errs.append("`has` must be a list, such as [\"kubernetes\"]")
    errs += [f"`{k}` must be an object" for k in ("cluster", "edge") if doc.get(k) is not None and not isinstance(doc[k], dict)]
    errs += [f"`{k}` must be text" for k in ("model_type", "platform", "task") if doc.get(k) is not None and not isinstance(doc[k], str)]
    if doc.get("context_keys") is not None and not (isinstance(doc["context_keys"], list) and all(isinstance(k, str) for k in doc["context_keys"])):
        errs.append("`context_keys` must be a list of field names")
    return errs


def goal_problems(doc: dict) -> list[str]:
    """Why a goal cannot be measured as written, found before anything runs."""
    slo = doc.get("slo")
    if slo is None:
        return []
    if not isinstance(slo, dict):
        return ["slo must be an object"]
    errs, name = [], slo.get("outcome_metric")
    if name is not None and not (isinstance(name, str) and METRIC_NAME.fullmatch(name)):
        errs.append(f"slo.outcome_metric must be the bare name of the field the benchmark prints, such as `seconds` or `ttft_ms_p95`, not {name!r}. "
                    "Say how it is measured in the recipe")
    errs += [f"slo.{k} must be a number, not {slo[k]!r}" for k in ("target", "target_ratio_to_baseline")
             if slo.get(k) is not None and (isinstance(slo[k], bool) or not isinstance(slo[k], (int, float)))]
    if slo.get("direction") not in (None, "lower", "higher"):
        errs.append("slo.direction must be `lower` or `higher`")
    guards = doc.get("guards")
    if guards is not None and not (isinstance(guards, list) and all(isinstance(g, dict) for g in guards)):
        errs.append("guards must be a list of objects with name, kind and limit")
    return errs


def keep_out_of_git(root: Path, *names: str) -> None:
    """Add names to .perf/.gitignore: missions made before a file existed do not list it."""
    gi = root / ".gitignore"
    text = gi.read_text() if gi.exists() else ""
    new = [n for n in names if n not in text.splitlines()]
    if new:
        gi.write_text(text + ("" if not text or text.endswith("\n") else "\n") + "\n".join(new) + "\n")


class Mission:
    """Thin accessor over the .perf/ directory."""

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else perf_dir()

    # paths
    @property
    def mission_path(self) -> Path: return self.root / "mission.json"
    @property
    def baseline_path(self) -> Path: return self.root / "baseline.json"
    @property
    def inventory_path(self) -> Path:
        """The workload fingerprint the context-inventory agent writes (workload.json; inventory.json is the old name)."""
        new = self.root / "workload.json"
        return new if new.exists() or not (self.root / "inventory.json").exists() else self.root / "inventory.json"
    @property
    def voids_path(self) -> Path: return self.root / "voids.jsonl"
    @property
    def ledger_path(self) -> Path: return self.root / "ledger.jsonl"
    @property
    def tried_path(self) -> Path: return self.root / "tried.jsonl"
    @property
    def baselines_history_path(self) -> Path: return self.root / "baselines.jsonl"
    @property
    def escalations_path(self) -> Path: return self.root / "escalations.jsonl"
    @property
    def confirmations_path(self) -> Path: return self.root / "confirmations.jsonl"

    @property
    def captures_path(self) -> Path: return self.root / "captures.jsonl"

    @property
    def regressions_path(self) -> Path: return self.root / "regressions.jsonl"

    @property
    def status_path(self) -> Path: return self.root / "status.jsonl"

    def exists(self) -> bool:
        """Also true when mission.json was removed: perfctl's own status record still says that there is a mission."""
        return self.mission_path.exists() or self.status_path.exists()

    def raw(self) -> dict:
        """mission.json as it stands. A missing file is damage, not "no mission", once perfctl recorded a status."""
        doc = read_json(self.mission_path)
        if doc is None and self.status_path.exists():
            raise Damaged(self.mission_path, None, "the file is missing, and only perfctl ends a mission")
        return doc or {}

    def status(self) -> str | None:
        """The status perfctl recorded last. Missions from before the record existed only have the field in mission.json."""
        rows = read_jsonl(self.status_path)
        return rows[-1].get("status") if rows else self.raw().get("status")

    def set_status(self, raw: dict, status: str) -> None:
        """The one way a mission changes status: the record decides, mission.json shows it."""
        new = not self.mission_path.exists()
        if new:  # integrity tracking starts with the mission file
            write_json(self.mission_path, dict(raw, status=status))
        append_jsonl(self.status_path, {"status": status, "at": now_iso()})
        if not new:  # after the record, so that a crash in between cannot look like Claude ending the mission
            write_json(self.mission_path, dict(raw, status=status))

    @property
    def switches_path(self) -> Path: return self.root / "approvals" / "mission.json"

    def switches(self) -> dict:
        """What a human decided for this mission. Lives under approvals/, which agents cannot write."""
        return read_json(self.switches_path, {}) or {}

    def _derived_target_holds(self, mission: dict, conf: dict) -> bool:
        """With a target relative to the first measurement, is the number beside it the one that the user saw or, when they saw none, the one that perfctl worked out? The hash leaves
        it out. Without a number the goal is the ratio, as the user confirmed it."""
        slo = mission.get("slo") or {}
        ratio, target = slo.get("target_ratio_to_baseline"), slo.get("target")
        if ratio is None or target is None or target == (conf.get("slo") or {}).get("target"):
            return True
        first = [r["median"] for r in read_jsonl(self.baselines_history_path) if r.get("iteration") == 0]  # the last one: the original may be measured again
        return (conf.get("slo") or {}).get("target") is None and bool(first) and target == round(first[-1] * ratio, 6)

    def tracing(self) -> bool:
        """Is the open mission the record that code keeps after /perf (D-038)? The mark lies in approvals/, so an edit of mission.json cannot turn another mission into one."""
        raw = read_json(self.mission_path) or {}
        return raw.get("mode") == "trace" and bool(self.switches().get("trace")) and not self.switches().get("paused") and self.status() == "active"

    def mission(self) -> dict:
        """mission.json with the human-only switches laid over it.

        Agents draft mission.json, so nothing in it can confirm the SLO, mark a sandbox, pause the
        method gate or end the mission (status.jsonl, see set_status). The switches come from approvals/mission.json
        (perfctl confirm-slo, sandbox, pause), and the confirmation holds only while the SLO, guards, budget, constraints and thresholds are the
        ones the human saw.
        """
        m = self.raw()
        m["status"] = self.status()
        th = dict(DEFAULT_THRESHOLDS)
        th.update(m.get("thresholds") or {})
        m["thresholds"] = th
        sw = self.switches()
        conf = sw.get("slo_confirmed") or {}
        # A goal confirmed for a light mission also holds for the stricter modes it may be handed to, never the other way round.
        m["confirmed_by_user"] = bool(conf) and conf.get("hash") in (confirmed_hash(m), confirmed_hash(dict(m, mode="light"))) and self._derived_target_holds(m, conf)
        m["confirmation_stale"] = bool(conf) and not m["confirmed_by_user"]
        # Set by `perfctl measure` in the light mode while the user has not answered (D-037). It holds for this goal only, and it is no confirmation.
        prov = sw.get("provisional") or {}
        from . import flags
        m["provisional"] = flags.on("provisional_goal") and m.get("mode") == "light" and not conf and bool(prov.get("hash")) and prov["hash"] == confirmed_hash(m) and self._derived_target_holds(m, prov)
        m["provisional_over"] = bool(prov) and not conf and not m["provisional"]  # the goal was changed, the user took the yes back, or the switch is off
        m["tracing"] = m.get("mode") == "trace" and bool(sw.get("trace"))  # nothing is held back: code writes down what happens
        m["may_work"] = m["confirmed_by_user"] or m["provisional"] or m["tracing"]
        sb = sw.get("sandbox") or {}
        m["environment"] = dict(m.get("environment") or {}, sandbox_host=bool(sb.get("host")),
                                sandbox_kube_contexts=list(sb.get("kube_contexts") or []))
        if m.get("status") == "paused" or sw.get("paused"):
            m["status"] = "paused" if sw.get("paused") else "active"
        if m.get("status") == "active" and not m["may_work"]:
            m["status"] = "draft"
        return m

    def baseline(self) -> dict | None:
        return read_json(self.baseline_path)

    def inventory(self) -> dict:
        doc = read_json(self.inventory_path, {})
        return doc if isinstance(doc, dict) else {}

    def context(self) -> dict:
        """The facts that, if changed, let a rejected idea be retried (anti-loop rule).

        Machine facts come from `perfctl inventory` (inventory/hardware.json, which agents cannot write)
        whenever the probe could read them, and the baseline recipe is hashed in. Only what the probe
        cannot see (the model, the engine, a remote cluster) is taken from the agent-written workload file,
        so an agent cannot reopen a rejected idea by retyping the driver version.
        """
        inv = self.inventory()
        keys = inv.get("context_keys") or CONTEXT_KEYS
        ctx = {k: inv.get(k) for k in keys}
        hw = read_json(self.root / "inventory" / "hardware.json") or {}
        nv = hw.get("nvidia") or {}
        gpus = nv.get("gpus") or []
        if gpus:
            ctx["hardware"] = ", ".join(g.get("name", "?") for g in gpus)
            ctx["driver"] = gpus[0].get("driver_version")
            ctx["cuda"] = nv.get("driver_cuda") or ctx.get("cuda")
        if hw:
            ctx["kernel"] = (hw.get("host") or {}).get("kernel")
        ctx["recipe"] = (self.baseline() or {}).get("recipe_hash")
        return ctx

    def context_hash(self) -> str:
        return stable_hash(self.context())

    def voids(self) -> list[dict]:
        return read_jsonl(self.voids_path)

    def ledger(self) -> list[dict]:
        return read_jsonl(self.ledger_path)

    def tried(self) -> list[dict]:
        return read_jsonl(self.tried_path)

    def escalations(self) -> list[dict]:
        return read_jsonl(self.escalations_path)

    def delegations(self) -> list[dict]:
        return read_jsonl(self.root / "delegations.jsonl")

    def confirmations(self) -> list[dict]:
        return read_jsonl(self.confirmations_path)

    def captures(self) -> list[dict]:
        return read_jsonl(self.captures_path)

    def regressions(self) -> list[dict]:
        return read_jsonl(self.regressions_path)

    def next_iteration(self) -> int:
        nums = []
        for d in ("contracts", "verdicts"):
            for p in (self.root / d).glob("*.json"):
                try:
                    nums.append(int(p.stem))
                except ValueError:
                    pass
        nums += [int(r.get("iteration", 0)) for r in self.ledger()]
        return (max(nums) + 1) if nums else 1

    def contract_path(self, n: int) -> Path:
        return self.root / "contracts" / f"{n:03d}.json"

    def verdict_path(self, n: int) -> Path:
        return self.root / "verdicts" / f"{n:03d}.json"

    def open_contracts(self) -> list[int]:
        out = []
        for p in sorted((self.root / "contracts").glob("*.json")):
            try:
                n = int(p.stem)
            except ValueError:
                continue
            v = read_json(self.verdict_path(n))
            if not v or v.get("verdict") == "suspicious":
                out.append(n)
        return out

    def latest_breakdown(self) -> dict | None:
        files = sorted((self.root / "breakdowns").glob("*.json"))
        return read_json(files[-1]) if files else None

    def archive(self, same_work: bool = False) -> Path | None:
        """Move a finished mission to history/NNN so a new goal can start; what describes the project and not the mission stays.

        A person's yes to the CPU in place of a GPU that cannot be used goes along to the next mission when they gave it after this one had ended, or when the next one takes over
        the same work (`same_work`). Otherwise it ends with the mission that it was given for.

        Ledgers and the integrity chain move together, so the old record can still be verified. The confirmation
        moves too: the new mission is a draft until a human confirms its goal.
        """
        if not self.exists() or self.status() not in ("done", "stopped") or self.switches().get("paused"):
            return None
        past = self.root / "history"
        past.mkdir(exist_ok=True)
        dest = past / f"{max([int(p.name) for p in past.iterdir() if p.name.isdigit()], default=0) + 1:03d}"
        dest.mkdir()
        for p in sorted(self.root.iterdir(), key=lambda p: (p.name == "mission.json", p.name == "status.jsonl")):  # these two last, so an interrupted move can be finished by a second init
            if p.name not in ("history", "trace", "bench", "recipes", "workload.json", ".gitignore"):
                p.rename(dest / p.name)
        for p in (dest / "approvals").glob("fallback-*.json"):
            row = read_json(p) or {}
            later = row.pop("for_the_next_mission", None)
            if not row.get("revoked") and (same_work or later):
                write_json(self.root / "approvals" / p.name, row)
        return dest

    def init(self, title: str = "") -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for d in SUBDIRS:
            (self.root / d).mkdir(exist_ok=True)
        if not self.exists():
            self.set_status({
                "title": title or "untitled mission",
                "created": now_iso(),
                "status": "draft",
                "persona": None,
                "task_type": None,
                "slo": {"outcome_metric": None, "direction": "lower", "target": None, "unit": None,
                        "target_ratio_to_baseline": None},
                "guards": [],
                "constraints": {"allowed_changes": [], "forbidden_changes": [], "compliance": []},
                "budget": {"max_iterations": 10, "max_gpu_hours": None, "deadline": None},
                "thresholds": dict(DEFAULT_THRESHOLDS),
            }, "draft")
        gi = self.root / ".gitignore"
        if not gi.exists():
            gi.write_text("profiles/\nsnapshots/\noutputs/\naudit.jsonl\n.audit-here\n.integrity.lock\n.mission.lock\nintent.json\n.stop-reminder\n*.nsys-rep\n*.ncu-rep\n")


def iter_numbers(values: Iterable) -> list[float]:
    return [float(v) for v in values]
