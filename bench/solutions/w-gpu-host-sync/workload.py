"""Reference fix: keep the loss sum and spike count on the device; read them once at the end."""
import os

import torch

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
DEV = "cuda" if torch.cuda.is_available() else "cpu"
D, B, STEPS = (32, 16, 10) if SMOKE else (512, 64, 1500)


def run(seed: int):
    torch.manual_seed(seed)
    model = torch.nn.Sequential(*[m for _ in range(6) for m in (torch.nn.Linear(D, D), torch.nn.ReLU())],
                                torch.nn.Linear(D, 1)).to(DEV)
    opt = torch.optim.SGD(model.parameters(), lr=1e-3)
    g = torch.Generator(device="cpu").manual_seed(seed)
    x = torch.randn(B, D, generator=g).to(DEV)
    y = torch.randn(B, 1, generator=g).to(DEV)
    total = torch.zeros((), device=DEV)
    spikes = torch.zeros((), device=DEV)
    params = list(model.parameters())
    for _ in range(STEPS):
        loss = torch.nn.functional.mse_loss(model(x), y)
        opt.zero_grad()
        loss.backward()
        gn = torch.linalg.vector_norm(torch.stack([torch.linalg.vector_norm(p.grad) for p in params]))
        spikes += (gn > 1e3).float()
        opt.step()
        total += loss.detach()
    return [float(total) / STEPS, float(spikes)]
