"""What the book teaches must not live in the agents' files only: agents can be switched off, the guides stay (docs/BOOK_COVERAGE.md)."""
import json
import re
import unittest

from helpers import ROOT

# Techniques the roster names that were once missing from the guides. When you add one to the roster, add it to a skill or card and here.
NAMED = ("cuda-checkpoint", "DP4A", "inline PTX", "SASS", "TMEM", "swizzling", "FlashMLA", "ThunderMLA", "FlexDecoding", "SimpleFSDP", "AutoParallel",
         "TorchDynamo", "PrimTorch", "ExecuTorch", "MLPerf", "debouncing", "hotspot", "slab", "PluggableAllocator")
AGENT_ONLY = re.compile(r"\b[A-Z]{2,}[A-Za-z]*\d*\b|\b[A-Z][a-z]+[A-Z]\w*")      # names: NUMA, TorchTitan, FP8
KNOWN = {"CD"}      # roster names that need no guide: CD (continuous delivery) is how a deployment is done, not a way to make it faster


def guides() -> str:
    files = [*(ROOT / "skills").rglob("*.md"), ROOT / "spec" / "scenarios.json"]
    return "\n".join(p.read_text(encoding="utf-8") for p in files).lower()


class TestBookKnowledge(unittest.TestCase):
    def test_named_techniques_are_in_a_guide(self):
        text = guides()
        self.assertEqual([n for n in NAMED if n.lower() not in text], [])

    def test_no_new_name_lives_in_the_roster_only(self):
        text = guides()
        roster = json.loads((ROOT / "spec" / "roster.json").read_text(encoding="utf-8"))
        only = {n: a["id"] for a in roster["agents"] for s in a["skills"] for n in AGENT_ONLY.findall(s) if n.lower().rstrip("s") not in text}
        self.assertEqual({n: a for n, a in only.items() if n not in KNOWN}, {}, "write it into a skill or a card, or add it to KNOWN with a reason")


if __name__ == "__main__":
    unittest.main()
