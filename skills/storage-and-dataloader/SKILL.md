---
name: storage-and-dataloader
description: Feeding GPUs and checkpointing cheaply. Use when the job is I/O bound or checkpoints stall training.
---

# Storage, data loading and checkpointing

## Required bandwidth first

Required read GB/s = samples/s per GPU x GPUs x bytes per sample (after decompression if decoded on the host). Compare to measured storage throughput (`gdsio`, `iostat -x 1`, `iotop`, `nvme smart-log` from nvme-cli; `fio` is outside the book but the standard disk benchmark, run it under `perfctl guard`). If storage is fast enough, the bottleneck is the loader, not the disk.

## DataLoader checklist

- `num_workers` scaled with GPUs and CPU cores per GPU; start at cores-per-GPU minus 1 and measure.
- `pin_memory=True`, `persistent_workers=True`, `prefetch_factor` 2-4, `non_blocking=True` on `.to(device)`.
- Move heavy decode and augmentation to the GPU (NVIDIA DALI, torchvision v2 on GPU, nvJPEG) or offline.
- Binary sharded formats (WebDataset tar shards, MosaicML MDS, Parquet, TFRecord) instead of millions of small files.
- Cache the hot set on local NVMe or in RAM; shard data across nodes so each reads its own part.
- Mechanism metric: GPU idle ms at step start; `DataLoader` wait time in the PyTorch profiler.

## Is all of the data there?

A faster loader can lose, repeat or reorder data without an error, and a loss curve hides it for a long time. When a change touches reading, sharding, shuffling or resuming, count both sides over one whole epoch before you compare times:

- samples (rows, files, tokens) that the source holds, that were read, and that reached the model: read + skipped + failed = source, and every skip has a reason. `drop_last`, a filter and a short last shard are reasons.
- the same per rank and worker: no sample twice, none missing (a sharded iterable dataset repeats all data in every worker unless it splits by `get_worker_info()`).
- bytes and, for data in time order, the first and last timestamp.
- after a resume from a checkpoint: the next sample is the one after the last one trained.

## Storage

Local NVMe RAID0 for scratch; parallel filesystems (Lustre, GPFS, WekaFS) with striping matched to file size; object stores with many concurrent range reads. GPUDirect Storage (`cuFile`, `gdsio`) skips the host bounce buffer for large reads.

## Dataset quality

Deduplicate and filter before training (NeMo Curator): fewer wasted steps is a performance gain.

## Checkpointing

- Async checkpoints (`torch.distributed.checkpoint.async_save`) and sharded state dicts (DCP) so each rank writes its own shard in parallel.
- Cadence: with checkpoint time C and mean time between failures M, the near-optimal interval is about sqrt(2 x C x M) (Young's formula). Plan with Training Resilience.
- Measure restore time, not only save time. A checkpoint you cannot restore quickly is not resilience.
- A whole GPU process, not only the model: `cuda-checkpoint` suspends CUDA in it, copies device memory to the host and frees the GPU, then CRIU saves the process. Useful for preemption and quick restarts. The time grows with the device memory in use and is limited by the host link. Try it on a copy of the job first.
- Mechanism metric: training stall per checkpoint (ms) and checkpoint overhead as % of wall time.
