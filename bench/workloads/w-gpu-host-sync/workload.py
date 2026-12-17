"""Small-model training loop that reads the loss and the gradient norm on the host every step."""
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
    total, spikes = 0.0, 0
    for _ in range(STEPS):
        loss = torch.nn.functional.mse_loss(model(x), y)
        opt.zero_grad()
        loss.backward()
        gn = torch.sqrt(sum((p.grad ** 2).sum() for p in model.parameters()))
        if gn.item() > 1e3:
            spikes += 1
        opt.step()
        total += loss.item()
    return [total / STEPS, float(spikes)]
