"""Several mission files written as one step: either all of them, or none.

A verdict touches its own file, both ledgers and the baseline. `commit` first writes everything it is about to do to
`.perf/intent.json` and records that file's digest in the integrity chain. From that record on the step counts as decided: if the
process is killed, the next perfctl command writes what is missing (`finish`). Before it nothing has been written, so the intent is
dropped. An intent that the chain does not know, or that was edited, is never carried out.

Tested against a process that is killed at any point. A power cut can also tear the last line of a file; that is reported as damage.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from . import integrity, redact

INTENT = integrity.INTENT


def reached(stage: str) -> None:
    """Called after each step that reaches the disk. Tests kill the process here."""


def _sync(f) -> None:
    f.flush()
    os.fsync(f.fileno())


def _put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        _sync(f)
    os.replace(tmp, path)


def commit(root: Path, what: str, writes: list, then: dict | None = None) -> None:
    """Carry out `writes`, a list of (path, data, append) as `state.write_json` and `state.append_jsonl` would write them.

    `then` says what the caller does next, such as putting files back. The step stays open until the caller calls `done`; if it never
    does, `finish` hands `then` to the next command. There is one intent at a time, so this belongs under the mission's lock."""
    with integrity.alone(root, what):
        _commit(Path(root), what, writes, then)


def _commit(root: Path, what: str, writes: list, then: dict | None) -> None:
    items = []
    for path, data, append in writes:
        clean = redact.deep(data)
        items.append({"file": Path(os.path.relpath(path, root)).as_posix(), "append": append, "was": integrity.digest(path), "size": path.stat().st_size if path.exists() else 0,
                      "text": json.dumps(clean, sort_keys=False, **({} if append else {"indent": 2})) + "\n"})
    text = json.dumps({"what": what, "at": integrity._now(), "writes": items, "then": then}, indent=1) + "\n"
    with integrity.lock(root):
        rows = integrity._rows(root)
        integrity.start_if_needed(root, rows)
        _put(root / INTENT, text)
        reached("intent written")
        integrity._append(root, rows, {"event": "intent", "what": what, "at": integrity._now(), "sha256": hashlib.sha256(text.encode()).hexdigest()})
    reached("intent recorded")
    _apply(root, items)
    if then is None:
        done(root)


def _apply(root: Path, items: list) -> None:
    for x in items:
        path, text = root / x["file"], x["text"].encode()
        tracked = integrity.rel(root, path) is not None
        with integrity.lock(root):
            rows = integrity._rows(root)
            last = integrity._last(rows).get(x["file"])
            now = path.read_bytes() if path.exists() else b""
            if (text in now[x["size"]:]) if x["append"] else now == text:  # an equal row from before this step does not count
                if not tracked or integrity.digest(path) == last:
                    continue
                alone = not x["append"] or now[x["size"]:] == text and (hashlib.sha256(now[:x["size"]]).hexdigest() == x["was"] or not x["size"])
                clean = last == x["was"] and alone  # only this step has touched it since
            else:
                clean = integrity.digest(path) == last
                if x["append"]:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with open(path, "ab") as f:
                        f.write(text)
                        _sync(f)
                else:
                    _put(path, x["text"])
                reached(f"{x['file']} written")
            if tracked:
                if not clean:
                    integrity._append(root, rows, {"event": "mismatch", "file": x["file"], "at": integrity._now(), "found": "", "expected": last})
                integrity._append(root, rows, {"event": "write", "file": x["file"], "at": integrity._now(), "sha256": integrity.digest(path)})
        reached(f"{x['file']} recorded")


def finish(root: Path) -> dict | None:
    """Write what an interrupted step still has to write. Returns it with its `then`; the caller does that and calls `done`."""
    root = Path(root)
    with integrity.lock(root):
        doc, problem = integrity.open_intent(root, integrity._rows(root))
        if problem:  # verify reports it, and nothing is judged until a human has looked
            return None
        if not doc:
            (root / INTENT).unlink(missing_ok=True)  # never decided, or finished but for this
            return None
    _apply(root, doc["writes"])
    return doc


def done(root: Path) -> None:
    with integrity.lock(root):
        integrity._append(root, integrity._rows(root), {"event": "done", "at": integrity._now()})
        reached("done recorded")
        (root / INTENT).unlink(missing_ok=True)
    reached("intent removed")
