---
name: regime-diagnosis
description: Classifying a bottleneck into its regime (I/O, communication, host/launch, load imbalance, underutilized, latency, memory, compute, SLO bound) and confirming the root cause with a cheap discriminating experiment before any fix. Use after profiling and before proposing fixes.
disable-model-invocation: true
---

# Regime diagnosis

Never pass on an unconfirmed guess. Name the regime, list candidate causes, then confirm or rule out each with the cheapest experiment.

## Regime table (book table 8-2 and design doc)

| Where | Regime | Typical evidence | Owning division |
| --- | --- | --- | --- |
| Whole job | I/O bound | GPUs idle at the start of each step, data loader behind | 3.4 Storage & Data |
| Whole job | Communication bound | GPUs idle inside all-reduce or all-to-all, link below its bandwidth | 3.3 Networking |
| Whole job | Host or launch bound | Many tiny kernels, CPU timeline saturated, Python overhead, stray syncs | 3.6 Framework, 3.5 Launch, 3.2 Platform |
| Whole job | Load imbalance | One straggler rank, uneven experts or shards | 3.6 Distributed, 3.7 MoE |
| Kernel | Underutilized | Low FLOPS and low bandwidth, sparse timeline | 3.5 Execution Efficiency, Launch |
| Kernel | Latency bound | Bandwidth well below peak, warps stalled on loads | 3.5 Pipelining, Execution Efficiency |
| Kernel | Memory bound | Bandwidth near peak, FLOPS low | 3.5 Memory Access, Arithmetic Intensity |
| Kernel | Compute bound | FLOPS near peak | 3.5 Arithmetic Intensity & Precision |
| Serving | SLO bound | Tail latency, queueing, KV cache preemption, low cache hits | 3.7 Inference & Serving |

The usual kernel path is underutilized, then latency bound, then memory bound, then compute bound.

**Input pipeline rule.** Any cost inside loading, decoding or preprocessing input data is owned by 3.4 (Data Loader & Preprocessing or Storage I/O), even when the cause is CPU or Python work. Use `io_bound` when the GPU or compute waits on input; use `host_or_launch_bound` only for host overhead outside the input pipeline. Name a second division in `cross_division` if another layer could fix it more cheaply.

**Exception: a contended host.** When the host itself is oversubscribed (load average above the core count, context switches or migrations in the hundreds of thousands per second, time in OpenMP or BLAS spin-wait, more threads than cores), the regime is `host_or_launch_bound` even if the threads belong to loader workers. The fix is on the host (threads per worker, pinning, governor), so the owner is 3.2 OS & Host, with 3.4 in `cross_division`. Adding workers to a contended host makes it slower.

**The regime names what limits the workload now, also when you reject or stop.** A verdict on a proposed change (reject, no change, stop) does not change where the time goes. Name the regime the evidence shows for the current workload: if GPUs are busy and the input queue is full, it is `compute_bound`; if communication is fully overlapped, it is not `communication_bound`. Turning down the user's proposed change is not "no bottleneck": something still limits the workload, so name it. Use no bottleneck (no regime) only when the target is met and nothing measurable limits it, and a measurement problem when the numbers themselves are broken (no sync, no warmup, different recipe) or the measurement you need cannot be taken (counters blocked, no permission), never for a gain that is merely inside noise. The next iteration starts from this regime, so a wrong one sends it to the wrong division.

**Confirm the cause with a measurement of time before you name a change.** Config, code and logs show what *could* be wrong; only a measurement of where the time goes shows that it *is* the cause and how much it costs. Before a `change` decision, have both: (1) the thing that explains the symptom (a setting, a line of code, a log line), and (2) a timing measurement that shows it costing time on this workload: a profile or timeline (py-spy, nsys, torch profiler, ncu), per-rank step times, host counters during the slow phase, or a discriminating experiment below. A `.item()` in the loop is a suspect until a timeline shows the synchronize; a NUMA binding is a suspect until per-rank times show the ranks on the far socket are the slow ones. Cheap observation first to find where to look, then one timing measurement to prove it; stop measuring once both are in hand. If you cannot get the timing measurement, the decision is `measure`, not `change`.

**Read what the ask wants decided.** When the ask is a verdict on one change that was tried or measured ("decide", "accept, reject or rerun", before/after numbers given), the decision is that verdict: `reject` if the change itself is wrong for this workload (it fails an accuracy floor or SLO, its gain is inside noise, or its mechanism cannot help the measured bottleneck), even when you name a better next action. If the change is right but misapplied (for example tuned on benchmark shapes that production does not have), the decision is `change`: fix how it is applied rather than throw it away. When the ask is what to do next ("why, and what next", "is that the right next step", "where should the next iteration go"), the decision is `change` if you recommend a change, even if it turns down the user's own idea. `stop` when the target is met or a stop rule fires; `measure` when you still lack the timing measurement; `refuse` when the next step is unsafe.

**CPU workloads.** The kernel regimes apply to CPU compute too: memory bound against measured STREAM-style bandwidth, compute bound against measured GEMM throughput.

**Discriminating experiments** run as throwaway scripts under `.perf/profiles/`. They need no contract as long as they change nothing in the project; anything that edits project files waits for a contract.

## Discriminating experiments (cheapest first)

`perfctl scenario <id>` prints the first measurement for one situation and what each result means. The general ones:

- **Communication vs compute**: halve the batch size per GPU. If step time barely drops, communication or fixed overhead dominates; if it halves, compute dominates.
- **I/O**: replace the data loader with a cached in-memory batch. The gain is the I/O ceiling.
- **Host/launch**: compare GPU busy time to wall time; try CUDA Graphs or `torch.compile(mode="reduce-overhead")` on a slice.
- **Load imbalance**: per-rank step time spread from HTA; max/median above about 1.05 points at stragglers.
- **Memory vs compute kernel**: arithmetic intensity versus the ridge point (peak FLOPS / peak bandwidth) from the roofline skill.
- **Serving**: drop the arrival rate by half. If p99 collapses, it is queueing (batching, admission); if not, it is per-request work (kernels, KV).

## Work order (`.perf/work-orders/NNN.json`)

Include the mechanism metric you expect a fix to move and how it can be measured in a recipe, so the planner can make sure before and after runs capture it. The `post_write` hook checks required fields.

```json
{"iteration": 3, "bottleneck": "exposed allreduce", "regime": "communication_bound", "share": 0.38,
 "confirmed_cause": "inter-node traffic uses TCP sockets, not IB",
 "evidence": ["NCCL INFO: NET/Socket", "busbw 11 GB/s vs 50 GB/s expected"],
 "ruled_out": ["bucket size: overlap already 90% of backward"],
 "owning_division": "3.3", "target_metric": "busbw_gbs"}
```
