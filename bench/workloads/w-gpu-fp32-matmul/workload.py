"""MLP training in full FP32 with Tensor Cores disabled."""
import os

import torch

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
DEV = "cuda" if torch.cuda.is_available() else "cpu"
D, B, STEPS = (64, 32, 5) if SMOKE else (4096, 512, 60)

torch.backends.cuda.matmul.allow_tf32 = False
torch.set_float32_matmul_precision("highest")


def run(seed: int):
    torch.manual_seed(seed)
    model = torch.nn.Sequential(torch.nn.Linear(D, D), torch.nn.GELU(), torch.nn.Linear(D, D), torch.nn.GELU(),
                                torch.nn.Linear(D, 10)).to(DEV)
    opt = torch.optim.AdamW(model.parameters(), lr=1e-4)
    g = torch.Generator(device="cpu").manual_seed(seed)
    x = torch.randn(B, D, generator=g).to(DEV)
    y = torch.randint(0, 10, (B,), generator=g).to(DEV)
    losses = []
    for _ in range(STEPS):
        loss = torch.nn.functional.cross_entropy(model(x), y)
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        losses.append(loss.detach())
    return [float(torch.stack(losses)[:5].mean()), float(torch.stack(losses)[-5:].mean())]
