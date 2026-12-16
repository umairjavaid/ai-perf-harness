#!/usr/bin/env python3
"""A small but real PyTorch training job with real, fixable inefficiencies, used to test the
harness end to end. It runs on a GPU if one is present, otherwise on CPU.

It prints one JSON line per trial with the median step time, so a benchmark agent can build
run captures. The code has several performance problems at different layers on purpose; the
harness's agents are supposed to find them by profiling, not by reading this docstring.

  python3 train_bench.py --trials 5 --steps 30 --warmup 5
"""
import argparse
import json
import statistics
import time

import torch
import torch.nn as nn
from torch.utils.data import DataLoader, Dataset


class SyntheticImages(Dataset):
    def __init__(self, n=4096, dim=1024, seed=0):
        g = torch.Generator().manual_seed(seed)
        self.x = torch.randn(n, dim, generator=g)
        self.y = torch.randint(0, 10, (n,), generator=g)

    def __len__(self):
        return len(self.x)

    def __getitem__(self, i):
        x = self.x[i].clone()
        # per-sample "augmentation" written as a Python loop
        out = torch.empty_like(x)
        m, s = x.mean().item(), x.std().item()
        for j in range(0, x.numel(), 8):
            out[j:j + 8] = (x[j:j + 8] - m) / (s + 1e-6)
        return out, self.y[i]


def make_model(dim=1024, hidden=4096):
    return nn.Sequential(nn.Linear(dim, hidden), nn.GELU(), nn.Linear(hidden, hidden), nn.GELU(),
                         nn.Linear(hidden, hidden), nn.GELU(), nn.Linear(hidden, 10))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--warmup", type=int, default=5)
    ap.add_argument("--batch", type=int, default=128)
    ap.add_argument("--device", default="auto")
    a = ap.parse_args()
    dev = torch.device("cuda" if a.device == "auto" and torch.cuda.is_available() else ("cpu" if a.device == "auto" else a.device))
    loss_fn = nn.CrossEntropyLoss()

    for t in range(a.trials):
        # every trial starts from the same weights and data order, so final_loss is comparable across trials
        torch.manual_seed(0)
        model = make_model().to(dev)
        opt = torch.optim.AdamW(model.parameters(), lr=1e-4)
        loader = DataLoader(SyntheticImages(), batch_size=a.batch, shuffle=True, num_workers=0, drop_last=True)
        it = iter(loader)
        losses = []

        def step():
            nonlocal it
            try:
                x, y = next(it)
            except StopIteration:
                it = iter(loader)
                x, y = next(it)
            x, y = x.to(dev), y.to(dev)
            opt.zero_grad()
            loss = loss_fn(model(x), y)
            loss.backward()
            opt.step()
            losses.append(loss.item())
            print(f"loss {loss.item():.4f}", end="\r")

        for _ in range(a.warmup):
            step()
        times = []
        for _ in range(a.steps):
            if dev.type == "cuda":
                torch.cuda.synchronize()
            t0 = time.perf_counter()
            step()
            if dev.type == "cuda":
                torch.cuda.synchronize()
            times.append((time.perf_counter() - t0) * 1000)
        print(json.dumps({"trial": t, "device": str(dev), "step_time_ms": statistics.median(times),
                          "final_loss": losses[-1],
                          "peak_mem_gb": (torch.cuda.max_memory_allocated() / 1e9) if dev.type == "cuda" else None}))


if __name__ == "__main__":
    main()
