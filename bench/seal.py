#!/usr/bin/env python3
"""Maintainer tool: seal or unseal the held-out (test) answer keys. Not for the harness.

  python3 bench/seal.py seal   --salt-file ~/private/salt.txt --private ~/private/test_keys.json
  python3 bench/seal.py unseal --private ~/private/test_keys.json      # restore plain keys to edit cases

`seal` moves the plain-text key (and its explanation) of every test-split case out of
the repository into the private file, and writes salted hashes to
bench/heldout/diagnose_keys.json so bench/score.py can still score the test split
when given the salt. Run it before committing new test cases. The private file and
the salt must never be committed or shown to the harness.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH))
import score  # noqa: E402


def _case_files():
    return sorted((BENCH / "cases" / "diagnose").glob("*.json"))


def seal(salt: str, private: Path) -> int:
    sp = score.splits()["diagnose"]
    priv = json.loads(private.read_text()) if private.exists() else {}
    sealed = score.heldout()
    n = 0
    for p in _case_files():
        data = json.loads(p.read_text())
        for c in data:
            if sp.get(c["id"]) == "test" and "key" in c:
                priv[c["id"]] = c["key"]
                sealed[c["id"]] = score.seal_key(c["key"], c["id"], salt)
                del c["key"]
                c["key_status"] = "held-out: scored with the private salt"
                n += 1
        p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    private.parent.mkdir(parents=True, exist_ok=True)
    private.write_text(json.dumps(priv, indent=2, ensure_ascii=False) + "\n")
    score.HELDOUT.parent.mkdir(parents=True, exist_ok=True)
    score.HELDOUT.write_text(json.dumps(dict(sorted(sealed.items())), indent=1) + "\n")
    print(f"sealed {n} case(s); {len(sealed)} held-out keys in total")
    return 0


def unseal(private: Path) -> int:
    priv = json.loads(private.read_text())
    n = 0
    for p in _case_files():
        data = json.loads(p.read_text())
        for c in data:
            if c["id"] in priv and "key" not in c:
                c["key"] = priv[c["id"]]
                c.pop("key_status", None)
                n += 1
        p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(f"restored {n} plain key(s); run seal again before committing")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["seal", "unseal"])
    ap.add_argument("--salt-file")
    ap.add_argument("--private", required=True, type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "seal":
        if not a.salt_file:
            sys.exit("seal: --salt-file is required")
        return seal(Path(a.salt_file).read_text().strip(), a.private)
    return unseal(a.private)


if __name__ == "__main__":
    sys.exit(main())
