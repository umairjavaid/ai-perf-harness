# Lessons from ecc

The owner asked on 2026-12-28 to build every strength of the ecc harness (affaan-m/ecc, version 2.2.3) that AIPERF lacked, "without breaking our harness's functionality". The list comes from a read of both codebases on that day; nothing of ecc was run. Class by the charter: OPEN SOURCE CORE unless the row says otherwise.

Rules for every item: nothing goes into perfctl's timing or verdict path. Advisory text is on and says so. Anything that can change what a mission does sits behind a flag in `scripts/aiperf/flags.py`, off by default, until a pre-registered comparison and a real-hardware check pass. Nothing here is validated on real GPU hardware.

| # | ecc strength | What AIPERF now has | Default | Status |
| --- | --- | --- | --- | --- |
| 1 | Real token and cost counts per session | `aiperf/cost.py`; the `observe` hook appends a row per turn to `.perf/cost.jsonl`; `perfctl cost` (or `--transcript FILE` for any session); one labelled line in the report. Prices: first-party list prices of 2026-12-10, replaced by a file named in `AIPERF_PRICES` | off (flag `cost_log`); `perfctl cost --transcript` works any time | implemented; an estimate, because the transcript format is Claude Code's and not documented |
| 2 | Prompt-injection block in every agent | rule 16 of `spec/base-prompt.md` (every agent and lead), one line in `rules/aiperf/always.md` for the main session | on (advisory text) | implemented |
| 3 | Reliability scores (pass@k, pass^k) | in umairjavaid/aiperf-bench | | planned |
| 4 | A git worktree per parallel worker | see the stack below | | planned |
| 5 | A second reviewer on another model | see the stack below | | planned |
| 6 | Facts before the first edit (GateGuard) | see the stack below | | planned |
| 7 | A repeated mistake becomes a hook rule (/hookify) | see the stack below | | planned |
| 8 | Protecting the checks themselves | see the stack below | | planned |
| 9 | A record of every tool call, opt-in | the `observe` hook appends each call to `.perf/tools.jsonl`: tool, its command or path cleaned of what looks like a secret, error or not, size of the answer | off (flag `tool_log`) | implemented |
| 10 | Installing only the parts you need | see the stack below | | planned |
| 11 | Running on other coding agents | see the stack below | | planned |
| 12 | A dashboard across many sessions (ecc2) | not built here: COMMERCIAL PLATFORM by the charter, it belongs in aiperf-platform | | not here |
| 13 | A desktop alert when a turn ends | the `observe` hook calls `notify-send`, or `osascript` on macOS | off (flag `notify`) | implemented |
| 14 | The route and its reason said up front | `perfctl start` prints `route`, `perfctl init --mode auto` prints `Route: ...`; `/perf` step 2 says it first | on (text only) | implemented |

Left out on purpose, as the comparison advised: ecc's learned "instincts" (taken from sessions with no measurement; AIPERF lets only judged results into memory), a model's score out of 10 as a pass line, picking agents by description text with nothing checking the pick, and long background jobs run by other models.

The `observe` hook runs after every tool call. With its flags off it reads them and exits: about 40 ms per call on the test machine.
