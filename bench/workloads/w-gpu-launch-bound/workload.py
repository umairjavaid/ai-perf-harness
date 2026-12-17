"""Batch-1 autoregressive decode of a tiny model: hundreds of small kernels per token."""
import os

import torch

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
DEV = "cuda" if torch.cuda.is_available() else "cpu"
D, LAYERS, TOKENS = (32, 2, 8) if SMOKE else (256, 12, 256)


class Block(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.ln = torch.nn.LayerNorm(D)
        self.fc1 = torch.nn.Linear(D, 4 * D)
        self.fc2 = torch.nn.Linear(4 * D, D)

    def forward(self, x):
        return x + self.fc2(torch.nn.functional.gelu(self.fc1(self.ln(x))))


def run(seed: int):
    torch.manual_seed(seed)
    emb = torch.nn.Embedding(1000, D).to(DEV)
    blocks = torch.nn.Sequential(*[Block() for _ in range(LAYERS)]).to(DEV).eval()
    head = torch.nn.Linear(D, 1000).to(DEV)
    tok = torch.tensor([1], device=DEV)
    out = []
    with torch.no_grad():
        for _ in range(TOKENS):
            h = blocks(emb(tok))
            tok = head(h).argmax(-1)
            out.append(tok)
    return [float(t) for t in torch.cat(out).cpu()]
