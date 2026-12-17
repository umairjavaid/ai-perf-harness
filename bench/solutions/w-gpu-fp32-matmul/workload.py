"""Reference fix: autocast matmuls to a Tensor Core dtype (BF16 on Ampere+, FP16 + GradScaler on Turing/T4)."""
import os

import torch

SMOKE = os.environ.get("BENCH_SMOKE") == "1"
DEV = "cuda" if torch.cuda.is_available() else "cpu"
D, B, STEPS = (64, 32, 5) if SMOKE else (4096, 512, 60)
BF16 = DEV == "cuda" and torch.cuda.is_bf16_supported() and torch.cuda.get_device_capability()[0] >= 8
DT = torch.bfloat16 if (BF16 or DEV == "cpu") else torch.float16


def run(seed: int):
    torch.manual_seed(seed)
    model = torch.nn.Sequential(torch.nn.Linear(D, D), torch.nn.GELU(), torch.nn.Linear(D, D), torch.nn.GELU(),
                                torch.nn.Linear(D, 10)).to(DEV)
    opt = torch.optim.AdamW(model.parameters(), lr=1e-4)
    scaler = torch.amp.GradScaler(DEV, enabled=(DT == torch.float16))
    g = torch.Generator(device="cpu").manual_seed(seed)
    x = torch.randn(B, D, generator=g).to(DEV)
    y = torch.randint(0, 10, (B,), generator=g).to(DEV)
    losses = []
    for _ in range(STEPS):
        with torch.autocast(DEV, dtype=DT):
            loss = torch.nn.functional.cross_entropy(model(x), y)
        opt.zero_grad(set_to_none=True)
        scaler.scale(loss).backward()
        scaler.step(opt)
        scaler.update()
        losses.append(loss.detach().float())
    return [float(torch.stack(losses)[:5].mean()), float(torch.stack(losses)[-5:].mean())]
