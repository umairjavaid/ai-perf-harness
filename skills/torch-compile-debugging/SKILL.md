---
name: torch-compile-debugging
description: Getting the most from torch.compile. Use when compiling a model or when compiled code is slower or wrong.
disable-model-invocation: true
---

# torch.compile debugging

## Modes

| Mode | Gives | Costs |
| --- | --- | --- |
| `default` | fusion, Triton kernels | moderate compile time |
| `reduce-overhead` | + CUDA Graph trees | memory for static pools, static shapes |
| `max-autotune` | + GEMM/conv autotuning, graphs | long compile time |
| `max-autotune-no-cudagraphs` | autotuning without graphs | |

Pick the highest mode the workload's shapes and memory allow. Compile time is not step time: exclude it from the recipe's timed region.

## Which stage is at fault

TorchDynamo captures the Python code as a graph (graph breaks, recompiles). AOT Autograd traces forward and backward together. PrimTorch reduces the operators to a small set. TorchInductor generates the kernels (fusion, autotuning). To find the stage of an error or a wrong number, compile with `backend="eager"` (Dynamo only), then `"aot_eager"` (adds AOT Autograd), then `"inductor"`: the first that fails names it.

## Graph breaks and recompiles

```bash
TORCH_LOGS="graph_breaks,recompiles,perf_hints" python train.py
python -c "import torch._dynamo as d; print(d.explain(model)(*example_inputs))"
TORCH_LOGS="output_code" python train.py    # Inductor's generated Triton/C++
tlparse <trace_dir>                          # with TORCH_TRACE=<dir>
```

Common causes: data-dependent control flow on tensor values, `.item()`, unsupported Python builtins, changing shapes (mark with `torch._dynamo.mark_dynamic` or use `dynamic=True`), changing global state. Fix the break or wrap the offending region with `torch.compiler.disable` deliberately.

## Regional compilation

Compile the repeated block (`for layer in model.layers: layer.compile()`) to cut compile time on large models with identical layers.

## Reading output before blaming the compiler

Check that pointwise ops fused, that GEMMs went to cuBLAS or a tuned Triton template, and that no unexpected `aten.copy_` or dtype conversion appears.

## Accuracy issues

`torch._dynamo.config.repro_after="aot"` and the minifier; compare compiled versus eager outputs with Correctness & Numerics; `TORCHINDUCTOR_FALLBACK_RANDOM=1` for RNG differences.

## Mechanism metrics

Graph count, graph breaks, recompiles per epoch, kernel count per step, compile seconds.

## PyTorch/XLA on TPU

`torch.compile` is not the path on TPU: PyTorch/XLA traces lazily and compiles each new graph with XLA. The same two
failures appear under other names. A **graph break** is a sync: `.item()`, printing a tensor, or an op with no XLA
lowering (it shows as an `aten::` counter in the metrics report and runs on the CPU). A **recompile** is a new graph,
usually from a new shape (`CompileTime` TotalSamples grows). Profile with `perfctl profile --tool torch-xla-metrics` and
use `perfctl mechanism --count --frame CompileTime` or `--frame aten::` as the mechanism metric. See the
tpu-xla-performance skill.
