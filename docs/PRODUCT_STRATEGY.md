# Product strategy

Source of truth: [CHARTER.md](CHARTER.md) (adopted 2026-12-19). This page is the short version. Where they differ, the charter wins.

## What AIPERF is

An AI performance engineering harness that runs inside Claude Code. It turns an ordinary ML engineer's Claude Code session into a systematic performance engineer for one workload: profile, find the dominant bottleneck, find the root cause, propose one fix, implement it, benchmark it, verify it, repeat.

The difference from a coding agent is method, not cleverness. Agents reason and propose. Deterministic code (`perfctl` and the hooks) decides whether a change counts: contracts, verdicts, baseline ratchet, stop rules, safety gates, human approvals.

## Two products

| | Product A: open-source AIPERF | Product B: commercial platform |
| --- | --- | --- |
| Who | an engineer or small team with one workload | an organization with many workloads, shared GPUs and several teams |
| Problem | "make this job faster, with proof" | "keep all our workloads optimized, continuously, without collisions" |
| Scope | one workload, including one distributed workload across many GPUs or nodes | many independent workloads across clusters and teams |
| Runs | locally, on the user's machines, with the user's own model access, no account with us | a separate service that drives the open engine through its CLI and JSON contracts |
| License | MIT | proprietary, separate repository |
| Status | exists (see [ARCHITECTURE.md](ARCHITECTURE.md), [VALIDATION.md](VALIDATION.md)) | not started; built only after customer validation (see [COMMERCIAL_PLATFORM.md](COMMERCIAL_PLATFORM.md)) |

The open-source engine is a complete product, not a trial edition. The paid platform is an operations layer on top of it, never a better optimizer. Boundaries: [OPEN_SOURCE_BOUNDARIES.md](OPEN_SOURCE_BOUNDARIES.md).

## How money is made

1. **Now:** paid performance engagements and managed optimization services, delivered with the open-source harness. No proprietary fork of the engine for consulting customers.
2. **Later, if validated:** a recurring subscription for the organization-wide platform, priced on managed workloads, clusters or GPU spend, not per seat. Candidate tiers (Team, Enterprise, Managed) are proposals, not commitments. No prices are set before customer discovery and unit economics.

## Positioning against what exists

From the 2026-12-19 architecture and autonomy audit:

- Kernel-level agents with the same method exist and are free (PyTorch KernelAgent, AMD GEAK). AIPERF's edge is breadth across layers and the verdict discipline, so the single-workload engine is hard to charge for and should stay open.
- Continuous optimization is a proven paid category (Akamas) but not for GPU and model-level work. Capacity tools (Dynamo Planner, Turbonomic) do not change code.
- Cross-workload orchestration of code-level optimization with verified results: nobody found doing it. That is the opening for Product B.

## Current goal

Release the standalone open-source optimizer in January 2027. Commercial work is limited to customer discovery until the engine has public evidence on datacenter GPUs. Plan: [ROADMAP.md](ROADMAP.md).
