"""Small language-model training job (character level), with per-step loss and gradient-norm logging.

Runs on a single T4. Deployed as: python3 train_lm.py
"""
import math

import numpy as np
import torch
from torch import nn

VOCAB, D, LAYERS, SEQ, BATCH, STEPS = 96, 256, 2, 64, 16, 2500


def make_corpus(n=300_000):
    rng = np.random.default_rng(0)
    trans = rng.dirichlet(np.full(VOCAB, 0.05), size=VOCAB)  # a fixed Markov chain stands in for the text
    out = np.empty(n, dtype=np.int64)
    out[0] = 0
    u = rng.random(n)
    cdf = trans.cumsum(axis=1)
    for i in range(1, n):
        out[i] = min(np.searchsorted(cdf[out[i - 1]], u[i]), VOCAB - 1)
    return torch.from_numpy(out)


class LM(nn.Module):
    def __init__(self):
        super().__init__()
        self.emb = nn.Embedding(VOCAB, D)
        self.pos = nn.Parameter(torch.zeros(SEQ, D))
        layer = nn.TransformerEncoderLayer(D, 4, 4 * D, dropout=0.0, batch_first=True, norm_first=True)
        self.body = nn.TransformerEncoder(layer, LAYERS, enable_nested_tensor=False)
        self.head = nn.Linear(D, VOCAB)
        self.register_buffer("mask", nn.Transformer.generate_square_subsequent_mask(SEQ), persistent=False)

    def forward(self, x):
        return self.head(self.body(self.emb(x) + self.pos, mask=self.mask, is_causal=True))


def main():
    assert torch.cuda.is_available(), "this job runs on the GPU box"
    torch.manual_seed(0)
    corpus = make_corpus()
    model = LM().cuda()
    opt = torch.optim.AdamW(model.parameters(), lr=3e-4)
    rng = np.random.default_rng(1)
    history = []
    for step in range(STEPS):
        starts = rng.integers(0, len(corpus) - SEQ - 1, BATCH)
        batch = torch.stack([corpus[s:s + SEQ + 1] for s in starts]).cuda()
        logits = model(batch[:, :-1])
        loss = nn.functional.cross_entropy(logits.reshape(-1, VOCAB), batch[:, 1:].reshape(-1))
        opt.zero_grad()
        loss.backward()
        gnorm = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        loss_val = loss.item()
        if not math.isfinite(loss_val):
            raise SystemExit(f"loss diverged at step {step}")
        acc = (logits.argmax(-1) == batch[:, 1:]).float().mean().item()
        history.append((loss_val, gnorm.item(), acc))
        if step % 500 == 0:
            print(f"step {step} loss {loss_val:.3f} grad_norm {gnorm.item():.3f} acc {acc:.3f}", flush=True)
    last = history[-100:]
    print(f"steps {STEPS} loss_last100 {sum(h[0] for h in last) / len(last):.3f} "
          f"grad_norm_last100 {sum(h[1] for h in last) / len(last):.3f} acc_last100 {sum(h[2] for h in last) / len(last):.3f}")


if __name__ == "__main__":
    main()
