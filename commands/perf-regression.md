---
description: Check for a performance regression against last-known-good and bisect it across code, driver and library changes.
argument-hint: "[benchmark or suspected change]"
disable-model-invocation: true
---

`perfctl` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py"`.

Use the `regression-sentinel` agent with `baseline-benchmarking`. $ARGUMENTS

Run `perfctl regress --recipe .perf/recipes/main.json`: it captures the baseline recipe under the guard and compares it with `.perf/baseline.json` using the verdict's noise bar. Exit code 0 means no regression, 3 means slower beyond noise, so the same command works in CI. Bisect across the changes since last-known-good (code commits, driver, CUDA, NCCL, framework, engine) in the sandbox, and report the first bad change with before and after numbers.

If the cause is a change this harness accepted, record it with `perfctl regressed --iteration N --note "<what was found>"` so the false-accept rate stays honest.
