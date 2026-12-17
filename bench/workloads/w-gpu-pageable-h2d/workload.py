"""Inference over batches that arrive in host memory; copies are pageable and blocking."""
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
    with torch.no_grad():
        for xb in batches(seed):
            xb = xb.to(DEV)
            acc += model(xb).sum(0)
    return acc.cpu().tolist()
