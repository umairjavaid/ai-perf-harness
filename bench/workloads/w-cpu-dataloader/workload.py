"""Tiny image-classifier training on CPU with per-pixel Python augmentation in the Dataset."""
import os

import torch
from torch.utils.data import DataLoader, Dataset

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
N, SIDE, EPOCHS = (256, 8, 1) if SMOKE else (4096, 24, 1)


class Images(Dataset):
    def __init__(self, seed):
        g = torch.Generator().manual_seed(seed)
        self.x = torch.rand(N, SIDE, SIDE, generator=g)
        self.y = torch.randint(0, 10, (N,), generator=g)

    def __len__(self):
        return N

    def __getitem__(self, i):
        img = self.x[i]
        out = torch.empty(SIDE, SIDE)
        flip = (i % 2) == 1  # deterministic per index
        for r in range(SIDE):
            for c in range(SIDE):
                v = float(img[r, SIDE - 1 - c] if flip else img[r, c])
                out[r, c] = (v - 0.5) / 0.25
        return out.reshape(-1), self.y[i]


def run(seed: int):
    torch.manual_seed(seed)
    ds = Images(seed)
    loader = DataLoader(ds, batch_size=64, shuffle=True, num_workers=0,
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
            losses.append(loss.item())
    return [sum(losses) / len(losses), losses[-1], float(sum(p.sum() for p in model.parameters()))]
