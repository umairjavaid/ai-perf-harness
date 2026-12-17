"""Feature transform stage of a ranking service: normalizes and gates dense features for every candidate batch.

Runs on the T4 serving box. Deployed as: python3 features.py
Candidate batches are generated here so the job is self-contained; in production they come from the feature store.
"""
import torch

BATCHES, ROWS, FEATURES = 1200, 16384, 2048


# Eager PyTorch runs each operation below as its own kernel, reading and writing the whole batch from memory each
# time (about 13 passes); torch.compile fuses the chain into one Triton kernel that reads x once and writes y once.
@torch.compile(dynamic=False)
def transform(x, mu, sigma, w):
    z = (x - mu) / sigma
    z = torch.clamp(z, -5.0, 5.0)
    gate = torch.sigmoid(z * w[0] + w[1])
    swish = z * torch.sigmoid(z)
    y = gate * swish + (1.0 - gate) * torch.tanh(z)
    return y * torch.rsqrt(y.abs() + 1.0)


def main():
    assert torch.cuda.is_available(), "this job runs on the GPU box"
    gen = torch.Generator(device="cuda").manual_seed(0)
    mu = torch.randn(FEATURES, device="cuda", generator=gen) * 0.1
    sigma = torch.rand(FEATURES, device="cuda", generator=gen) + 0.5
    w = torch.randn(2, FEATURES, device="cuda", generator=gen)
    col_sum = torch.zeros(FEATURES, dtype=torch.float64, device="cuda")
    row_max = torch.zeros((), device="cuda")
    with torch.no_grad():
        for _ in range(BATCHES):
            x = torch.randn(ROWS, FEATURES, device="cuda", generator=gen)
            y = transform(x, mu, sigma, w)
            col_sum += y.sum(dim=0, dtype=torch.float64)
            row_max = torch.maximum(row_max, y.sum(dim=1).max())
    print(f"batches {BATCHES} mean {col_sum.mean().item() / (BATCHES * ROWS):.6f} "
          f"c0 {col_sum[0].item() / (BATCHES * ROWS):.6f} c1 {col_sum[1].item() / (BATCHES * ROWS):.6f} "
          f"row_max {row_max.item():.3f}")


if __name__ == "__main__":
    main()
