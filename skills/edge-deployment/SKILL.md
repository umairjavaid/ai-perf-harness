---
name: edge-deployment
description: Making a model fast and frugal on an edge device. Use when `perfctl platform` says edge-remote or the target is a board, phone or NPU.
disable-model-invocation: true
---

# Edge deployment

On a device the outcome is usually tail latency or energy per inference, the guard is heat, and memory is a hard wall.
This support is **implemented and tested on recorded output; not yet validated on a real device**.

## Declare the device and study it

```json
{"platform": "edge-remote", "edge": {"device": "jetson", "target": "me@orin.local", "max_temp_c": 80}}
```

`perfctl inventory --edge` reads the device over ssh or adb, read-only: the L4T release and power mode (`nvpmodel -q`)
and one tegrastats sample on Jetson; model, SoC, Android version, battery and thermal state on Android. Record the
power mode in the ledger: results under MAXN and under 15 W are different experiments.

## Measure

- `perfctl recipe init --kind trtexec` (Jetson, TensorRT engine) or `--kind tflite` (Android, `benchmark_model`) writes a
  recipe whose command runs on the device and whose outcome is p99 latency or average latency. Set `items_per_trial` so
  the run gets `energy_mj_per_item` from the guard's power samples (tegrastats `VDD_IN`).
- The guard reads the device's temperature once a second and stops the run at `edge.max_temp_c`. A before/after pair
  where only one side throttled is voided, as on a GPU host. Let the device cool between runs; heat soak is real noise.
- Per-layer time: `perfctl profile --tool trtexec --device edge --out .perf/profiles/NNN-trt.json -- trtexec ... --exportProfile=...`
  (copy the file back first), or `--tool tflite-benchmark` with `benchmark_model --enable_op_profiling=true` output.
- PyTorch models on phones and embedded devices can also run through ExecuTorch, which exports and profiles them. The harness has no recipe or
  parser for it: write the timing script in `.perf/bench/`, and check which operators the chosen backend takes over.

## Usual wins, each one contract

| Symptom (measured) | Change to test | Guard to keep |
| --- | --- | --- |
| latency dominated by a few layers in FP32 | FP16, then INT8 with calibration on real inputs | accuracy floor on the device's own outputs |
| ops fall back to the CPU (TFLite delegate log, TensorRT unsupported layers) | replace the op, or a delegate / plugin that supports it | accuracy floor |
| GPU busy but DLA idle on Jetson | move supported layers to DLA (`--useDLACore`) with GPU fallback | p99 latency, accuracy |
| p99 far above p50 | fix input shapes, pin memory, avoid first-run allocation in the timed loop | p50 |
| throttling after a minute | lower the work per inference or the clock target, not just the run length | sustained throughput |

## What the harness never does

- Flash firmware, JetPack, or a phone's bootloader (`flash.sh`, `sdkmanager`, `fastboot flash`, `adb reboot bootloader`):
  refused even with an approval; the owner does it.
- Change power modes or clocks (`nvpmodel -m`, `jetson_clocks`), install apps (`adb install`) or system settings
  without the owner's approval of that exact command. A sandbox host mark does not cover a device.
