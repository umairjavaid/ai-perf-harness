---
description: Check for a performance regression against last-known-good and bisect it across code, driver and library changes.
argument-hint: "[benchmark or suspected change]"
---

Use the `regression-sentinel` agent with `baseline-benchmarking`. $ARGUMENTS

Rerun the baseline recipe and compare with `.perf/baseline.json` using `perfctl stats`. A slowdown beyond twice the noise is a regression. Bisect across the changes since last-known-good (code commits, driver, CUDA, NCCL, framework, engine) in the sandbox, and report the first bad change with before and after numbers.

If the cause is a change this harness accepted, record it with `perfctl regressed --iteration N --note "<what was found>"` so the false-accept rate stays honest.
