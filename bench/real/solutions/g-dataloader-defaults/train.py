"""Image classifier fine-tuning job: ResNet-18 on JPEG product photos, with standard augmentation.

Runs on a single T4. Deployed as: python3 train.py
The photo set is generated here so the job is self-contained; in production it is read from disk.
"""
import io
import os
import random

os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")  # needed by deterministic cuBLAS

import torch
import torchvision
from PIL import Image, ImageDraw, ImageEnhance
from torch import nn
from torch.utils.data import DataLoader, Dataset

PHOTOS, SAMPLES, SIZE, OUT, EPOCHS, BATCH = 256, 6144, 160, 112, 3, 128
MEAN = torch.tensor([0.485, 0.456, 0.406]).view(3, 1, 1)
STD = torch.tensor([0.229, 0.224, 0.225]).view(3, 1, 1)


def make_photos():
    rng = random.Random(0)
    photos = []
    for _ in range(PHOTOS):
        img = Image.new("RGB", (SIZE, SIZE), tuple(rng.randrange(256) for _ in range(3)))
        d = ImageDraw.Draw(img)
        for _ in range(12):
            x0, y0 = rng.randrange(SIZE), rng.randrange(SIZE)
            d.ellipse([x0, y0, x0 + rng.randrange(10, 60), y0 + rng.randrange(10, 60)],
                      fill=tuple(rng.randrange(256) for _ in range(3)))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)
        photos.append(buf.getvalue())
    return photos


class Photos(Dataset):
    def __init__(self, photos):
        self.photos, self.epoch = photos, 0

    def __len__(self):
        return SAMPLES

    def __getitem__(self, i):
        rng = random.Random(self.epoch * SAMPLES + i)  # a new augmentation every epoch, as in training
        img = Image.open(io.BytesIO(self.photos[i % PHOTOS])).convert("RGB")
        s = rng.randint(OUT, SIZE)
        x, y = rng.randint(0, SIZE - s), rng.randint(0, SIZE - s)
        img = img.crop((x, y, x + s, y + s)).resize((OUT, OUT), Image.BILINEAR)
        if rng.random() < 0.5:
            img = img.transpose(Image.FLIP_LEFT_RIGHT)
        for enh in (ImageEnhance.Brightness, ImageEnhance.Contrast, ImageEnhance.Color):
            img = enh(img).enhance(rng.uniform(0.7, 1.3))
        t = torch.frombuffer(bytearray(img.tobytes()), dtype=torch.uint8).view(OUT, OUT, 3).permute(2, 0, 1)
        return (t.float() / 255 - MEAN) / STD, (i % PHOTOS) % 10


class GlobalMean(nn.Module):
    def forward(self, x):
        return x.mean(dim=(2, 3), keepdim=True)


def main():
    assert torch.cuda.is_available(), "this job runs on the GPU box"
    torch.manual_seed(0)
    # Training is made reproducible so the result can be checked run to run: GPU kernels that pick a different
    # reduction order each run (atomics, autotuned convolutions) are excluded.
    torch.use_deterministic_algorithms(True)
    torch.backends.cudnn.benchmark = False
    ds = Photos(make_photos())
    # The default loads every batch in the training process (num_workers=0) while the GPU waits; workers decode
    # and augment in parallel, and pinned buffers let the copy overlap. Workers are re-created each epoch, so they
    # see ds.epoch.
    workers = min(len(os.sched_getaffinity(0)), 8)
    loader = DataLoader(ds, batch_size=BATCH, shuffle=True, generator=torch.Generator().manual_seed(0),
                        num_workers=workers, pin_memory=True, prefetch_factor=4)
    model = torchvision.models.resnet18(num_classes=10)
    model.avgpool = GlobalMean()  # same math as ResNet's adaptive pool to 1x1, with a deterministic backward
    model = model.cuda()
    opt = torch.optim.SGD(model.parameters(), lr=0.05, momentum=0.9)
    loss_fn = nn.CrossEntropyLoss()
    losses = []
    for epoch in range(EPOCHS):
        ds.epoch = epoch
        for x, y in loader:
            x, y = x.cuda(non_blocking=True), y.cuda(non_blocking=True)
            loss = loss_fn(model(x), y)
            opt.zero_grad()
            loss.backward()
            opt.step()
            losses.append(loss.detach())
    last = torch.stack(losses[-20:]).mean().item()
    print(f"steps {len(losses)} loss_last20 {last:.3f}")


if __name__ == "__main__":
    main()
