"""Reference fix: pad inputs to a few length buckets so the compiled graph is reused; slice the result."""
import os

import torch

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
DEV = "cuda" if torch.cuda.is_available() else "cpu"
D, CALLS = (32, 6) if SMOKE else (512, 48)
BUCKETS = (256, 512, 1024)


def lengths(seed):
    g = torch.Generator().manual_seed(seed)
    return [int(x) for x in torch.randint(64, 1024, (CALLS,), generator=g)]


def run(seed: int):
    torch.manual_seed(seed)
    model = torch.nn.Sequential(torch.nn.Linear(D, 4 * D), torch.nn.GELU(), torch.nn.Linear(4 * D, D)).to(DEV).eval()
    fn = torch.compile(model, dynamic=False)
    g = torch.Generator(device="cpu").manual_seed(seed)
    out = []
    with torch.no_grad():
        for n in lengths(seed):
            x = torch.randn(n, D, generator=g).to(DEV)
            m = next(b for b in BUCKETS if b >= n)
            xp = torch.nn.functional.pad(x, (0, 0, 0, m - n))
            out.append(float(fn(xp)[:n].float().mean()))
    return out
