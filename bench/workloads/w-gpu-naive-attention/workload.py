"""Causal self-attention that materializes the full score matrix."""
import math
import os

import torch

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
DEV = "cuda" if torch.cuda.is_available() else "cpu"
DT = torch.float16 if DEV == "cuda" else torch.float32
B, H, S, Dh, REPS = (1, 2, 64, 16, 2) if SMOKE else (4, 16, 2048, 64, 20)


def run(seed: int):
    g = torch.Generator(device="cpu").manual_seed(seed)
    q, k, v = (torch.randn(B, H, S, Dh, generator=g).to(DEV, DT) for _ in range(3))
    mask = torch.triu(torch.ones(S, S, device=DEV, dtype=torch.bool), 1)
    acc = torch.zeros((), device=DEV, dtype=torch.float32)
    for _ in range(REPS):
        scores = (q @ k.transpose(-1, -2)) / math.sqrt(Dh)
        scores = scores.masked_fill(mask, float("-inf"))
        p = torch.softmax(scores.float(), dim=-1).to(DT)
        o = p @ v
        acc += o.float().abs().mean()
    return [float(acc)]
