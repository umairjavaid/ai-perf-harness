"""Document embedding job: encodes a corpus with a 6-layer transformer encoder and writes summary statistics.

Runs on the team's T4 inference box. Deployed as: python3 embed.py
"""
import torch
from torch import nn

DOCS, SEQ, BATCH, VOCAB, D = 24576, 128, 64, 30000, 512


class Encoder(nn.Module):
    def __init__(self):
        super().__init__()
        self.tok = nn.Embedding(VOCAB, D)
        self.pos = nn.Embedding(SEQ, D)
        layer = nn.TransformerEncoderLayer(D, nhead=8, dim_feedforward=2048, batch_first=True, dropout=0.0)
        self.layers = nn.TransformerEncoder(layer, num_layers=6, enable_nested_tensor=False)
        self.norm = nn.LayerNorm(D)

    def forward(self, ids):
        x = self.tok(ids) + self.pos(torch.arange(ids.shape[1], device=ids.device))
        return self.norm(self.layers(x)).mean(dim=1)


def main():
    assert torch.cuda.is_available(), "this job runs on the GPU box"
    torch.manual_seed(0)
    model = Encoder().eval().cuda().half()  # T4: FP16 runs on Tensor Cores; FP32 (no TF32 on Turing) does not
    g = torch.Generator().manual_seed(1)
    corpus = torch.randint(0, VOCAB, (DOCS, SEQ), generator=g)
    norms, total = [], torch.zeros(D, dtype=torch.float64, device="cuda")
    with torch.no_grad():
        for i in range(0, DOCS, BATCH):
            emb = model(corpus[i:i + BATCH].cuda())
            norms.append(emb.float().norm(dim=1))
            total += emb.double().sum(dim=0)
    norms = torch.cat(norms)
    mean = (total / DOCS).cpu()
    print(f"docs {DOCS} mean_norm {norms.mean().item():.4f} max_norm {norms.max().item():.4f} "
          f"mean_abs {mean.abs().mean().item():.5f} e0 {mean[0].item():.4f} e1 {mean[1].item():.4f}")


if __name__ == "__main__":
    main()
