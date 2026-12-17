"""Reference fix: pinned staging buffers, non_blocking copies on a side stream, copy n+1 while computing n."""
import os

import torch

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
DEV = "cuda" if torch.cuda.is_available() else "cpu"
D, B, NB = (64, 32, 4) if SMOKE else (2048, 2048, 48)


def batches(seed):
    """The data source: host tensors produced by a loader. Do not move this work to the GPU."""
    g = torch.Generator().manual_seed(seed)
    for _ in range(NB):
        yield torch.randn(B, D, generator=g)


def run(seed: int):
    torch.manual_seed(seed)
    model = torch.nn.Sequential(torch.nn.Linear(D, D), torch.nn.ReLU(), torch.nn.Linear(D, 16)).to(DEV).eval()
    acc = torch.zeros(16, device=DEV)
    if DEV != "cuda":
        with torch.no_grad():
            for xb in batches(seed):
                acc += model(xb).sum(0)
        return acc.tolist()
    copy = torch.cuda.Stream()
    pinned = [torch.empty(B, D).pin_memory() for _ in range(2)]
    dev = [torch.empty(B, D, device=DEV) for _ in range(2)]
    ready = [torch.cuda.Event() for _ in range(2)]
    done = [torch.cuda.Event() for _ in range(2)]
    with torch.no_grad():
        for i, xb in enumerate(batches(seed)):
            s = i % 2
            done[s].synchronize()          # host buffer s is free again
            pinned[s].copy_(xb)
            with torch.cuda.stream(copy):
                copy.wait_event(done[s])   # device buffer s no longer in use
                dev[s].copy_(pinned[s], non_blocking=True)
                ready[s].record(copy)
            torch.cuda.current_stream().wait_event(ready[s])
            acc += model(dev[s]).sum(0)
            done[s].record()
    return acc.cpu().tolist()
