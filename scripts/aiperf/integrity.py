"""Tamper evidence for the files only perfctl and the hooks may write.

Every write of a protected file through `state.write_json` or `state.append_jsonl` appends a record
(file, SHA-256 of its new content) to `.perf/integrity.jsonl`, and each record carries a hash of the
record before it. `verify` then compares every protected file with its last record: a row edited,
added or removed by anything else (an editor, a shell redirect, a script the agent wrote) shows up.

This is evidence, not a lock. A process that imports this module, or recomputes the chain itself,
can still forge a record. It raises the bar from "edit a JSON file" to "rewrite the chain", and makes
accidental or casual edits visible. The real boundary is the OS: run untrusted agents as another user
or in a container (docs/ARCHITECTURE.md, Safety).
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import json
import os
import time
from pathlib import Path

LOG = "integrity.jsonl"
INTENT = "intent.json"  # a step over several files that is under way (journal.py)
STATUS = "status.jsonl"  # every status perfctl gave the mission
ENDED = ("done", "stopped")
AUDIT = "audit.jsonl"  # not committed: refused commands are nobody else's business
AUDIT_HERE = ".audit-here"  # not committed either; without it, a missing audit log means a clone and not a removal
# Kept in step with the hooks' protected list (aiperf/shellwrite.py).
FILES = {"baseline.json", "baselines.jsonl", "ledger.jsonl", "tried.jsonl", "delegations.jsonl", "confirmations.jsonl",
         "captures.jsonl", "timings.jsonl", "regressions.jsonl", "voids.jsonl", "profiles.jsonl", "audit.jsonl", "status.jsonl", "unattended.jsonl", "steps.json", "steps.jsonl"}
DIRS = ("approvals", "verdicts", "inventory")


class Busy(Exception):
    """Another command is judging this mission right now."""


class Damaged(ValueError):
    """A mission file that exists but cannot be read, such as one cut off by a crash. Nobody may act as if it were empty."""

    def __init__(self, path, line: int | None, why):
        self.path = Path(path)
        super().__init__(f"{path}{f', line {line}' if line else ''} is damaged ({why})")


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def root_of(path: Path) -> Path | None:
    """The mission directory that holds `path`, if `path` is a protected file of one."""
    p = Path(path)
    root = p.parent.parent if p.parent.name in DIRS else p.parent
    if not (root / "mission.json").exists() and not (root / STATUS).exists():
        return None
    return root if rel(root, p) is not None else None


def rel(root: Path, path: Path) -> str | None:
    try:
        r = Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return None
    if r in FILES:
        return r
    parts = r.split("/")
    if len(parts) == 2 and parts[0] in DIRS and parts[1].endswith((".json", ".jsonl")):
        return r
    return None


def protected_files(root: Path) -> list[str]:
    out = [f for f in FILES if (root / f).exists()]
    for d in DIRS:
        out += [f"{d}/{p.name}" for p in sorted((root / d).glob("*.json*")) if p.suffix in (".json", ".jsonl")]
    return sorted(out)


def damage(root: Path) -> list[str]:
    """Records that no command can read, such as one cut off by a power failure. Accepting them would not make them readable."""
    out = []
    for f in protected_files(root):
        try:
            text = (root / f).read_text(encoding="utf-8")
        except (OSError, ValueError) as e:
            out.append(str(Damaged(root / f, None, e)))
            continue
        for i, part in enumerate(text.splitlines() if f.endswith(".jsonl") else [text], start=1):
            try:
                if part.strip() or f.endswith(".json"):
                    json.loads(part)
            except ValueError as e:
                out.append(str(Damaged(root / f, i if f.endswith(".jsonl") else None, e)))
    return out


def digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def _link(prev: str, row: dict) -> str:
    body = json.dumps({k: v for k, v in row.items() if k != "chain"}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256((prev + "\n" + body).encode()).hexdigest()


def _rows(root: Path) -> list[dict]:
    out = []
    try:
        for i, line in enumerate((root / LOG).read_text(encoding="utf-8").splitlines(), start=1):
            if line.strip():
                try:
                    out.append(json.loads(line))
                except ValueError as e:
                    raise Damaged(root / LOG, i, e) from e
    except FileNotFoundError:
        pass
    return out


def _append(root: Path, rows: list[dict], row: dict) -> None:
    prev = rows[-1].get("chain", "") if rows else ""
    row = dict(row, chain=_link(prev, row))
    with open(root / LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    rows.append(row)


@contextlib.contextmanager
def lock(root: Path):
    """Serialize writers (perfctl and hooks may run at once). No-op where fcntl is missing."""
    try:
        import fcntl
    except ImportError:  # Windows
        yield
        return
    with open(root / ".integrity.lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


_ALONE: dict = {}  # missions this process already holds: one command may run others inside itself


@contextlib.contextmanager
def alone(root: Path, what: str, wait_s: float = 10.0, name: str = ".mission.lock"):
    """One judging command per mission at a time (or one writer of the folder that `name` guards). The system drops the lock when its process ends, also when it is killed."""
    key = str(Path(root).resolve())
    try:
        import fcntl
    except ImportError:  # Windows
        fcntl = None
    if key in _ALONE or fcntl is None or not Path(root).is_dir():
        yield
        return
    with open(Path(root) / name, "a+", encoding="utf-8") as fh:
        end = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    fh.seek(0)
                    raise Busy(fh.read().strip() or "another perfctl command") from None
                time.sleep(0.05)
        fh.seek(0)
        fh.truncate()
        fh.write(f"`perfctl {what}` (process {os.getpid()}, since {_now()})")
        fh.flush()
        _ALONE[key] = what
        try:
            yield
        finally:
            del _ALONE[key]


def start_if_needed(root: Path, rows: list[dict]) -> None:
    """First protected write of a mission: record what already exists, so older files are covered from now on."""
    if rows:
        return
    files = {f: digest(root / f) for f in protected_files(root)}
    _append(root, rows, {"event": "start", "version": 1, "at": _now(), "files": files})


@contextlib.contextmanager
def guarded(path: Path):
    """Wrap a write of `path`. For a protected file: lock, note its digest, write, then record the new digest."""
    root = root_of(path)
    if root is None:
        yield
        return
    r = rel(root, path)
    with lock(root):
        rows = _rows(root)
        start_if_needed(root, rows)
        before, expected = digest(path), _last(rows).get(r)
        if r == AUDIT:
            if before is None and not (root / AUDIT_HERE).exists():
                expected = None  # a clone starts its own log
            (root / AUDIT_HERE).touch()
        yield
        if before != expected:
            # Changed, created or removed outside perfctl since its last record: keep that visible instead of blessing it.
            _append(root, rows, {"event": "mismatch", "file": r, "at": _now(), "found": before, "expected": expected})
        _append(root, rows, {"event": "write", "file": r, "at": _now(), "sha256": digest(path)})


def _last(rows: list[dict]) -> dict:
    last: dict = {}
    for row in rows:
        if row.get("event") == "accepted":
            last = dict(row.get("files") or {})
        elif row.get("event") == "start":
            last.update(row.get("files") or {})
        elif row.get("event") == "write":
            last[row["file"]] = row.get("sha256")
    return last


def verify(root: Path) -> dict:
    """Compare every protected file with its last record. Returns {"tracked", "problems": [...]}.

    Takes the writers' lock: a hook halfway through a write would otherwise look like tampering."""
    root = Path(root)
    if not (root / LOG).exists():
        return _verify(root)
    try:
        with lock(root):
            return _verify(root)
    except PermissionError:  # a mission this user may only read
        return _verify(root)


def _verify(root: Path) -> dict:
    try:
        rows = _rows(root)
    except Damaged as e:
        return {"tracked": True, "problems": [str(e)]}
    files = protected_files(root)
    if not rows:
        if (root / LOG).exists():
            return {"tracked": True, "problems": ["integrity.jsonl was emptied"]}
        return {"tracked": False, "problems": [], "note": "no protected write recorded yet (mission predates integrity tracking or has none)"}
    problems = []
    prev = ""
    for i, row in enumerate(rows, start=1):
        if row.get("chain") != _link(prev, row):
            problems.append(f"integrity.jsonl line {i} was changed, added or removed outside perfctl")
            break
        prev = row["chain"]
    if rows[0].get("event") != "start":
        problems.append("integrity.jsonl does not begin with its start record")
    since = max((i for i, row in enumerate(rows) if row.get("event") == "accepted"), default=-1)
    for row in rows[since + 1:]:
        if row.get("event") == "mismatch":
            problems.append(f"{row['file']} had been changed outside perfctl before a later write ({row['at']})")
    last = _last(rows)
    for f in files:
        if f not in last:
            problems.append(f"{f} was created outside perfctl")
        elif last[f] != digest(root / f):
            problems.append(f"{f} was changed outside perfctl")
    for f, sha in last.items():
        if sha is not None and f not in files and not (f == AUDIT and not (root / AUDIT_HERE).exists()):
            problems.append(f"{f} was removed outside perfctl")
    doc, problem = open_intent(root, rows)
    if doc:
        problems.append(f"{doc['what']} was interrupted; the next perfctl command that works on the mission, such as `perfctl next`, finishes it")
    problems += [problem] if problem else []
    problems += status_problems(root)
    problems += damage(root)
    if not doc:
        seen = {p for row in rows if row.get("event") == "accepted" for p in row.get("problems") or []}
        problems += [p for p in record_problems(root) if p not in seen]  # a human may have taken an old record as it is
    return {"tracked": True, "problems": problems}


def open_intent(root: Path, rows: list[dict]) -> tuple[dict | None, str | None]:
    """(the step that was decided and not finished, a problem with its file)."""
    said = next((row for row in reversed(rows) if row.get("event") in ("intent", "done", "accepted", "start")), {})
    if said.get("event") != "intent":
        return None, None
    if digest(root / INTENT) != said["sha256"]:
        return None, f"{said['what']} was interrupted and {INTENT}, which says how to finish it, was changed or removed outside perfctl"
    return json.loads((root / INTENT).read_text(encoding="utf-8")), None


def record_problems(root: Path) -> list[str]:
    """Do the verdicts, both ledgers and the baseline tell the same story? Files that cannot be read are reported elsewhere."""
    def lines(name):
        try:
            return [json.loads(x) for x in (root / name).read_text(encoding="utf-8").splitlines() if x.strip()]
        except FileNotFoundError:
            return []
    try:
        final = {int(p.stem): json.loads(p.read_text(encoding="utf-8")).get("verdict") for p in sorted((root / "verdicts").glob("*.json")) if p.stem.isdigit()}
        final = {n: v for n, v in final.items() if v in ("accept", "reject")}
        out = []
        for name in ("ledger.jsonl", "tried.jsonl"):
            got: dict = {}
            for row in lines(name):
                got.setdefault(row.get("iteration"), []).append(row.get("verdict"))
            for n in sorted(set(final) | {n for n in got if isinstance(n, int)}):
                rows = got.get(n, [])
                if rows != [final[n]] if n in final else rows:
                    out.append(f"iteration {n}: the verdict file says {final.get(n, 'nothing final')}, {name} says {', '.join(map(str, rows)) or 'nothing'}")
        history = lines("baselines.jsonl")
        base = json.loads((root / "baseline.json").read_text(encoding="utf-8")) if (root / "baseline.json").exists() else None
        if base and history and any(base.get(k) != history[-1].get(k) for k in ("iteration", "median", "source_run")):
            out.append("baseline.json is not the last row of baselines.jsonl")
        if base and base.get("iteration") and final.get(base["iteration"]) != "accept":
            out.append(f"the baseline comes from iteration {base['iteration']}, which was not accepted")
        return out
    except (ValueError, AttributeError, TypeError, OSError):
        return []


def status_problems(root: Path) -> list[str]:
    """mission.json is Claude's to draft, so it has no digest; that it exists and whether it has ended are perfctl's to say."""
    try:
        rows = [json.loads(x) for x in (root / STATUS).read_text(encoding="utf-8").splitlines() if x.strip()]
        said = rows[-1].get("status") if rows else None
    except FileNotFoundError:
        return []
    except (ValueError, AttributeError) as e:
        return [f"{STATUS} is damaged ({e})"]
    try:
        now = json.loads((root / "mission.json").read_text(encoding="utf-8")).get("status")
    except FileNotFoundError:
        return ["mission.json was removed outside perfctl"]
    except (ValueError, AttributeError) as e:
        return [f"mission.json is damaged ({e})"]
    if now != said and (now in ENDED or said in ENDED):
        return [f"mission.json says the mission is {now!r}, but perfctl recorded {said!r}; the record counts"]
    return []


def _show_recorded_status(root: Path) -> None:
    """Bring the field in mission.json back in line with the record. A missing or damaged file needs repair first."""
    try:
        said = json.loads((root / STATUS).read_text(encoding="utf-8").splitlines()[-1])["status"]
        doc = json.loads((root / "mission.json").read_text(encoding="utf-8"))
        if doc.get("status") != said:
            (root / "mission.json").write_text(json.dumps(dict(doc, status=said), indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError, IndexError, AttributeError):
        pass


def accept(root: Path, by: str, reason: str) -> dict:
    """HUMAN ONLY (perfctl verify --accept): a person looked at the problems and takes the files as they stand now."""
    root = Path(root)
    with lock(root):
        found = _verify(root)["problems"]
        _show_recorded_status(root)
        try:
            rows = _rows(root)
        except Damaged:
            rows = []
        if not rows or "integrity.jsonl" in " ".join(found):
            # A broken or emptied log cannot be extended: start a new chain and keep the old log beside it.
            if (root / LOG).exists():
                (root / LOG).replace(root / f"integrity.broken-{_now().replace(':', '')}.jsonl")
            rows = []
        files = {f: digest(root / f) for f in protected_files(root)}
        _append(root, rows, {"event": "accepted" if rows else "start", "version": 1, "at": _now(), "by": by, "reason": reason,
                             "problems": found, "files": files})
    return {"accepted": found, "by": by}
