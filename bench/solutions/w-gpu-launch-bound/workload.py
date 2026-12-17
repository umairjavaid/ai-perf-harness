"""Reference fix: capture one decode step in a CUDA Graph and replay it per token (static input/output buffers)."""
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

    def step(t):
        return head(blocks(emb(t))).argmax(-1)

    out = []
    with torch.no_grad():
        if DEV != "cuda":
            tok = torch.tensor([1])
            for _ in range(TOKENS):
                tok = step(tok)
                out.append(tok)
            return [float(t) for t in torch.cat(out)]
        static_in = torch.tensor([1], device=DEV)
        s = torch.cuda.Stream()
        s.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(s):
            for _ in range(3):  # warm up allocations outside the graph
                step(static_in)
        torch.cuda.current_stream().wait_stream(s)
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph):
            static_out = step(static_in)
        static_in.fill_(1)
        hist = torch.empty(TOKENS, dtype=torch.long, device=DEV)
        for i in range(TOKENS):
            graph.replay()
            hist[i] = static_out[0]
            static_in.copy_(static_out)
        return [float(t) for t in hist.cpu()]
