# TPU example (not yet validated on a real TPU)

`jax_bench.py` is a small JAX training step and `recipe.json` measures it with `perfctl capture`. They exist to check the
`tpu-vm` platform on a free Colab TPU or a Cloud TPU VM. Until such a run is recorded in `docs/VALIDATION.md`, TPU
support is implemented and tested on recorded output only.

On the TPU machine, from a checkout of this repo:

```bash
pip install -U "jax[tpu]"                    # Colab TPU runtimes already have it
python3 scripts/perfctl.py init --title "TPU check"
python3 scripts/perfctl.py inventory && python3 scripts/perfctl.py platform   # expect: active: tpu-vm
python3 scripts/perfctl.py capture --recipe examples/tpu/recipe.json --out .perf/runs/tpu-check.json
python3 scripts/perfctl.py profile --iteration 1 --phase before --tool jax-profiler --memory-gb 8 --device tpu \
  --out .perf/profiles/001-jax/ -- python3 examples/tpu/jax_bench.py --trials 1 --steps 10 --profile-dir .perf/profiles/001-jax
```

What to record for VALIDATION.md: the chip type from `perfctl platform`, the run file (its `telemetry.job_seen_on_gpu`
must be true and `backend` must be `tpu`), and the profile's `.top.json`.
