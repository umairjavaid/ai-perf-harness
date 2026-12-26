#!/usr/bin/env python3
"""Train a small character-level GPT on Python source code and save it as model.pt, with prompts.json beside it.

The text is the source of a few standard library modules, so there is nothing to download. About a minute on a laptop CPU.
"""
import argparse, inspect, json, textwrap  # noqa: E401  (the text below)

import torch
import torch.nn.functional as F

from generate import CONTEXT, GPT


def main():
    torch.manual_seed(0)
    text = "".join(inspect.getsource(m) for m in (argparse, inspect, textwrap))
    chars = sorted(set(text))
    ids = torch.tensor([chars.index(c) for c in text])
    split = int(len(ids) * 0.95)  # the prompts come from the part the model never saw
    model = GPT(len(chars))
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3)
    for step in range(300):
        at = torch.randint(split - CONTEXT - 1, (16,)).tolist()
        x = torch.stack([ids[i:i + CONTEXT // 2] for i in at])
        y = torch.stack([ids[i + 1:i + 1 + CONTEXT // 2] for i in at])
        loss = F.cross_entropy(model(x).flatten(0, 1), y.flatten())
        opt.zero_grad()
        loss.backward()
        opt.step()
        if step % 50 == 0 or step == 299:
            print(f"step {step}: loss {loss.item():.2f}", flush=True)
    torch.save({"chars": chars, "model": model.state_dict()}, "model.pt")
    held_out = text[split:]
    json.dump([held_out[i * 500:i * 500 + 32] for i in range(8)], open("prompts.json", "w"), indent=1)


if __name__ == "__main__":
    main()
