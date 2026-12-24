# Decisions

Newest first. Each entry: date, decision, why, status. "Proposed" means waiting for the owner. Licensing, public releases, production changes and commercial boundaries are always the owner's call.

## D-012 Public beta before the datacenter missions (accepted, 2026-12-24)

The owner asked for the minimum needed to release. The first public version is a beta, 0.3.0-beta.1, from this repository and its existing history. It states what is not validated. The datacenter missions (P0-7 to P0-10) now gate v1.0, not the beta. The owner makes the repository public.

## D-011 MIT core with a separate proprietary layer (accepted, 2026-12-24)

The owner chose open core: this repository is released under the MIT license, and any paid product is a proprietary layer in its own repository. This settles D-008. It does not change the boundaries: everything that makes one mission correct, safe or fast stays here. MIT lets anyone, competitors included, reuse the core; the owner accepts that. Making the repository public is a separate decision (D-012).

## D-010 Stop gate on by default; tamper evidence for mission state (accepted, 2026-12-19)

The owner approved four fixes from the 2026-12-19 production check: refresh the eval ratchet, log every hook refusal, make protected `.perf/` files tamper-evident, and turn the Stop gate on in the default `standard` profile. Behavior change: a session in an active mission can no longer end a turn while a contract waits for its verdict unless `AIPERF_HOOK_PROFILE=minimal`. `strict` stays as a name and currently equals `standard`.

## D-009 First release is built from PR 10 (done, 2026-12-19)

PR 8 and PR 10 are merged into `main`.

## D-008 License (settled by D-011)

The repository had no LICENSE file. The 2026-12-19 audit recommends a permissive license. The owner chose MIT on 2026-12-24.

## D-007 Adopt the AIPERF master charter (accepted, 2026-12-19)

[CHARTER.md](CHARTER.md) is the governing document: open-source engine first and complete; a separate commercial operations platform only after customer validation; consulting revenue now. Every feature is classified before it is built.

## D-006 Two products, one engine (accepted, 2026-12-19)

The open engine does single-workload optimization, including one distributed workload. The commercial platform coordinates many workloads and teams and calls the engine through documented interfaces only. See [OPEN_SOURCE_BOUNDARIES.md](OPEN_SOURCE_BOUNDARIES.md).

## D-005 Benchmark lives in a separate repo (on main, 2026-12-18)

`umairjavaid/aiperf-bench` holds datasets, cases, solutions and run records; this repo holds harness files only, so the harness cannot leak cases (PR 9 was closed and PR 10 moves the benchmark out).

## D-004 Every agent has a caller (on main, 2026-12-18)

Agents without a caller were removed (73 to 40 files). The reason given then was that Claude Code subagents could not start subagents; newer versions allow it. The rule stays because starting every agent from the main session keeps delegations logged and gated in one place. A repo test enforces it.

## D-003 No verdict without a profile (on main)

Every mode profiles before a change and again after an accepted one; breakdowns must cite real profiler files.

## D-002 Agents are generated from one roster (on main, 2026-12-17)

`spec/roster.json` generates `agents/*.md`; CI fails on drift.

## D-001 Scorekeeping is code (on main, 2026-12-17)

Contracts, verdicts, baseline ratchet, stop rules and gates live in `perfctl` and hooks with tests, not in prompts.
