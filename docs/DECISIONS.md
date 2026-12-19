# Decisions

Newest first. Each entry: date, decision, why, status. "Proposed" means waiting for the owner. Licensing, public releases, production changes and commercial boundaries are always the owner's call.

## D-010 Stop gate on by default; tamper evidence for mission state (accepted, 2026-12-19)

The owner approved four fixes from the 2026-12-19 production check: refresh the eval ratchet, log every hook refusal, make protected `.perf/` files tamper-evident, and turn the Stop gate on in the default `standard` profile. Behavior change: a session in an active mission can no longer end a turn while a contract waits for its verdict unless `AIPERF_HOOK_PROFILE=minimal`. `strict` stays as a name and currently equals `standard`.

## D-009 First release is built from PR 10 (proposed, 2026-12-19)

PR 10 contains PR 8 and `main`, passes CI, 177 unit tests and 133 of 136 evals. Proposed path: merge PR 10 into `main` and close PR 8 as included in it. Waiting for the owner.

## D-008 License (open, 2026-12-19)

The repository has no LICENSE file and is private. The 2026-12-19 audit recommends a permissive license. Choice (for example Apache-2.0 or MIT) and timing of making the repo public are the owner's decision.

## D-007 Adopt the AIPERF master charter (accepted, 2026-12-19)

[CHARTER.md](CHARTER.md) is the governing document: open-source engine first and complete; a separate commercial operations platform only after customer validation; consulting revenue now. Every feature is classified before it is built.

## D-006 Two products, one engine (accepted, 2026-12-19)

The open engine does single-workload optimization, including one distributed workload. The commercial platform coordinates many workloads and teams and calls the engine through documented interfaces only. See [OPEN_SOURCE_BOUNDARIES.md](OPEN_SOURCE_BOUNDARIES.md).

## D-005 Benchmark lives in a separate repo (in PR 10, not merged yet, 2026-12-18)

`umairjavaid/aiperf-bench` holds datasets, cases, solutions and run records; this repo holds harness files only, so the harness cannot leak cases (PR 9 was closed and PR 10 moves the benchmark out).

## D-004 Every agent has a caller (in PR 8, not merged yet, 2026-12-18)

Claude Code subagents cannot call each other and nothing runs in the background, so agents without a caller were removed (73 to 40 files). A repo test enforces it.

## D-003 No verdict without a profile (in PR 10, not merged yet)

Every mode profiles before a change and again after an accepted one; breakdowns must cite real profiler files.

## D-002 Agents are generated from one roster (on main, 2026-12-17)

`spec/roster.json` generates `agents/*.md`; CI fails on drift.

## D-001 Scorekeeping is code (on main, 2026-12-17)

Contracts, verdicts, baseline ratchet, stop rules and gates live in `perfctl` and hooks with tests, not in prompts.
