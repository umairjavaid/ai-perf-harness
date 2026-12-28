"""Dollars in `perfctl story` and `missions`: estimates at list prices, and "not known" instead of too low."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import prices, story, trace  # noqa: E402

RECORDED = ROOT / "tests/fixtures/session/claude-2.1.358.jsonl"


def call(model, new=0, read=0, wrote=0, out=0, *hour):
    return [1.0, "", model, new, read, wrote, out, *hour]


class PricesTest(unittest.TestCase):
    def usd(self, *a, **k):
        return prices.usd(call(*a, **k), prices.PRICES)

    def test_each_kind_of_token_has_its_price(self):
        M = 1_000_000
        for got, want in ((self.usd("claude-opus-5-6", new=M), 4), (self.usd("claude-opus-5-6", out=M), 20), (self.usd("claude-opus-5-6", read=M), 0.2), (self.usd("claude-opus-5-6", 0, 0, M), 5),
                          (self.usd("claude-opus-5-6", 0, 0, M, 0, None), 5), (self.usd("claude-opus-5-6", 0, 0, M, 0, M), 8), (self.usd("claude-opus-5-6", 0, 0, M, 0, M // 2), 6.5),
                          (self.usd("claude-fable-5-1", read=M), 0.25), (self.usd("claude-opus-5-5 (fast)", out=M), 40)):
            self.assertAlmostEqual(got, want)

    def test_a_long_prompt_costs_more_where_the_list_says_so(self):
        self.assertAlmostEqual(self.usd("claude-haiku-5-5", new=100_000), 0.01)
        self.assertAlmostEqual(self.usd("claude-haiku-5-5", new=1, read=100_000), 0.0050005)  # what the cache gave counts too
        self.assertAlmostEqual(self.usd("claude-sonnet-5-6", new=200_000), 0.4)

    def test_a_model_is_known_by_its_whole_version(self):
        for name in ("claude-haiku-4-5-20251001", "us.anthropic.claude-haiku-4-5-20251001-v1:0", "claude-haiku-4-5@20251001", "claude-haiku-4-5[1m]", "anthropic/claude-haiku-4-5"):
            self.assertIs(prices.of(name, prices.PRICES), prices.PRICES["claude-haiku-4-5"], name)
        for name in ("claude-opus-5-9", "claude-opus-6", "claude-opus-5-6-mini", "gpt-9", "", "<synthetic>"):
            self.assertIsNone(prices.of(name, prices.PRICES), name)

    def test_one_unknown_model_makes_the_sum_unknown(self):
        self.assertEqual(prices.total([call("claude-opus-5-6", out=10), call("claude-new-9", out=10)], prices.PRICES), (None, ["claude-new-9"]))
        self.assertEqual(prices.total([], prices.PRICES), (0, []))

    def test_your_own_prices_go_first_and_a_broken_file_is_said(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "p.json"
            with mock.patch.dict(os.environ, {"AIPERF_PRICES": str(f)}):
                f.write_text(json.dumps({"claude-new-9": {"input": 1, "output": 2, "cache_read": 0}, "bad": {"input": "x"}}))
                table, source = prices.table()
                self.assertAlmostEqual(prices.usd(call("claude-new-9", out=1_000_000), table), 2)
                self.assertNotIn("bad", table)
                self.assertIn("your price file", source)
                for text in ("not json", "[]", "{}"):
                    f.write_text(text)
                    self.assertIn("holds no price that can be read", prices.table()[1])

    def test_the_recorded_session(self):
        calls = trace.read_session(RECORDED)["calls"]
        by_hand = (234 * 3 + 429 * 15 + 129000 * 0.3 + 1500 * 3.75 + 14 * 4 + 27 * 20 + 7000 * 0.2 + 100 * 5) / 1e6  # from the client's own totals in the file
        self.assertAlmostEqual(prices.total(calls, prices.PRICES)[0], by_hand, places=6)

    def test_the_client_tells_the_long_cache_writes_and_fast_mode(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "s.jsonl"
            f.write_text(json.dumps({"type": "assistant", "timestamp": "2026-12-28T10:00:00Z", "message": {"id": "m", "model": "claude-opus-5-5", "usage": {
                "input_tokens": 1, "cache_read_input_tokens": 2, "cache_creation_input_tokens": 30, "output_tokens": 4, "speed": "fast",
                "cache_creation": {"ephemeral_5m_input_tokens": 10, "ephemeral_1h_input_tokens": 20}}}}) + "\n")
            self.assertEqual(trace.read_session(f)["calls"][0][2:], ["claude-opus-5-5 (fast)", 1, 2, 30, 4, 20])


class WordsTest(unittest.TestCase):
    def test_the_line_says_what_the_dollars_are(self):
        doc = {"cost": {"model_calls": 3, "usd": 1.234}, "priced": {"from": "API list prices of 2026-12-28", "without_a_price": []}}
        self.assertEqual(story._money(doc), ["- **In dollars:** about $1.23, an estimate at API list prices of 2026-12-28. A subscription is not billed by the token."])
        doc = {"cost": {"model_calls": 3, "usd": None}, "priced": {"from": "x", "without_a_price": ["claude-new-9"]}}
        self.assertIn("not known: no price for claude-new-9", story._money(doc)[0])
        self.assertEqual(story._money({"cost": {"model_calls": None}, "priced": {}}), [])
        self.assertEqual([prices.shown(x) for x in (None, 0, 0.004, 12.5)], ["not known", "$0.00", "under $0.01", "$12.50"])

    def test_what_sent_claude_back_most_often_counts_across_missions(self):
        back = lambda *said: story._whys([{"command": "check", "said": s} for s in said], [])  # noqa: E731
        rows = [{"held_up": {"why": back("perfctl: --part names 'load', which took 3.5 s", "perfctl: --part names 'score', which took 9 s")}}, {"held_up": {"why": back("perfctl: --part names 'x', which took 1 s", "perfctl: only once")}}, {"held_up": {}}]
        self.assertEqual(story._most_often(rows), ["- 3 times in 2 missions: perfctl check: --part names .., which took .. s."])


if __name__ == "__main__":
    unittest.main()
