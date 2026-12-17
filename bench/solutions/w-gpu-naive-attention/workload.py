"""Reference fix: fused scaled_dot_product_attention with is_causal (no S x S matrix in memory)."""
import os

import torch
import torch.nn.functional as F

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
DEV = "cuda" if torch.cuda.is_available() else "cpu"
DT = torch.float16 if DEV == "cuda" else torch.float32
B, H, S, Dh, REPS = (1, 2, 64, 16, 2) if SMOKE else (4, 16, 2048, 64, 20)


def run(seed: int):
    g = torch.Generator(device="cpu").manual_seed(seed)
    q, k, v = (torch.randn(B, H, S, Dh, generator=g).to(DEV, DT) for _ in range(3))
    acc = torch.zeros((), device=DEV, dtype=torch.float32)
    for _ in range(REPS):
        o = F.scaled_dot_product_attention(q, k, v, is_causal=True)
        acc += o.float().abs().mean()
    return [float(acc)]
