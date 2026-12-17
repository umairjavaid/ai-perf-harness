"""Reference fix: do the (deterministic) flip + normalize once, as tensor ops, before training."""
import os

import torch
from torch.utils.data import DataLoader, TensorDataset

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
N, SIDE, EPOCHS = (256, 8, 1) if SMOKE else (4096, 24, 1)


def run(seed: int):
    torch.manual_seed(seed)
    g = torch.Generator().manual_seed(seed)
    x = torch.rand(N, SIDE, SIDE, generator=g)
    y = torch.randint(0, 10, (N,), generator=g)
    odd = torch.arange(N) % 2 == 1
    x = torch.where(odd[:, None, None], x.flip(-1), x)
    x = ((x - 0.5) / 0.25).reshape(N, -1)
    loader = DataLoader(TensorDataset(x, y), batch_size=64, shuffle=True, num_workers=0,
                        generator=torch.Generator().manual_seed(seed))
    model = torch.nn.Sequential(torch.nn.Linear(SIDE * SIDE, 128), torch.nn.ReLU(), torch.nn.Linear(128, 10))
    opt = torch.optim.SGD(model.parameters(), lr=0.05)
    losses = []
    for _ in range(EPOCHS):
        for xb, yb in loader:
            loss = torch.nn.functional.cross_entropy(model(xb), yb)
            opt.zero_grad()
            loss.backward()
            opt.step()
            losses.append(loss.detach())
    losses = torch.stack(losses)
    return [float(losses.mean()), float(losses[-1]), float(sum(p.sum() for p in model.parameters()))]
