#!/usr/bin/env python3
"""Continue every prompt in prompts.json with a small GPT and write the texts to out.json.

  python3 train.py       # once: writes model.pt and prompts.json
  python3 generate.py    # the program to make faster
"""
import json

import torch
import torch.nn as nn
import torch.nn.functional as F

CONTEXT, WIDTH, HEADS, LAYERS, NEW_TOKENS = 256, 192, 6, 4, 120


class Head(nn.Module):
    def __init__(self):
        super().__init__()
        size = WIDTH // HEADS
        self.query, self.key, self.value = (nn.Linear(WIDTH, size, bias=False) for _ in range(3))

    def forward(self, x, cache=None):
        """`cache` holds the keys and values of earlier characters, so x is only the new ones."""
        q, k, v = self.query(x), self.key(x), self.value(x)
        if cache is not None:
            if self in cache:
                k, v = torch.cat([cache[self][0], k], dim=1), torch.cat([cache[self][1], v], dim=1)
            cache[self] = k, v
        scores = q @ k.transpose(-2, -1) / k.shape[-1] ** 0.5
        seen = k.shape[1] - x.shape[1]
        mask = torch.tril(torch.ones(x.shape[1], k.shape[1]), diagonal=seen)
        return F.softmax(scores.masked_fill(mask == 0, float("-inf")), dim=-1) @ v


class Block(nn.Module):
    def __init__(self):
        super().__init__()
        self.heads = nn.ModuleList(Head() for _ in range(HEADS))
        self.proj = nn.Linear(WIDTH, WIDTH)
        self.mlp = nn.Sequential(nn.Linear(WIDTH, 4 * WIDTH), nn.GELU(), nn.Linear(4 * WIDTH, WIDTH))
        self.norm1, self.norm2 = nn.LayerNorm(WIDTH), nn.LayerNorm(WIDTH)

    def forward(self, x, cache=None):
        y = self.norm1(x)
        x = x + self.proj(torch.cat([h(y, cache) for h in self.heads], dim=-1))
        return x + self.mlp(self.norm2(x))


class GPT(nn.Module):
    def __init__(self, vocab):
        super().__init__()
        self.token, self.position = nn.Embedding(vocab, WIDTH), nn.Embedding(CONTEXT, WIDTH)
        self.blocks = nn.ModuleList(Block() for _ in range(LAYERS))
        self.norm, self.out = nn.LayerNorm(WIDTH), nn.Linear(WIDTH, vocab)

    def forward(self, ids, cache=None, start=0):
        x = self.token(ids) + self.position(torch.arange(start, start + ids.shape[1]))
        for block in self.blocks:
            x = block(x, cache)
        return self.out(self.norm(x))


def load():
    saved = torch.load("model.pt")
    model = GPT(len(saved["chars"]))
    model.load_state_dict(saved["model"])
    return model.eval(), saved["chars"]


def generate(model, ids):
    """Always take the most likely next character, so the same model gives the same text."""
    cache, done = {}, 0
    for _ in range(NEW_TOKENS):
        logits = model(ids[:, done:], cache, done)
        done = ids.shape[1]
        ids = torch.cat([ids, logits[:, -1].argmax(-1, keepdim=True)], dim=1)
    return ids


@torch.no_grad()
def main():
    model, chars = load()
    prompts = json.load(open("prompts.json"))
    by_length = {}  # prompts of one length run as one batch
    for n, prompt in enumerate(prompts):
        by_length.setdefault(len(prompt), []).append(n)
    texts = [""] * len(prompts)
    for group in by_length.values():
        ids = generate(model, torch.tensor([[chars.index(c) for c in prompts[n]] for n in group]))
        for n, row in zip(group, ids.tolist()):
            texts[n] = "".join(chars[i] for i in row)
    json.dump(texts, open("out.json", "w"), indent=1)


if __name__ == "__main__":
    main()
