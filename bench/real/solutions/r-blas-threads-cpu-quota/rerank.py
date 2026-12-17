"""Re-rank service batch job: for each request, score the query batch against its candidate passages and keep
the top 5 per query."""
import hashlib
import numpy as np

DIM, QUERIES, CANDIDATES, REQUESTS, TOP = 384, 16, 300, 2500, 5


def main():
    rng = np.random.default_rng(7)
    passages = rng.standard_normal((CANDIDATES * 8, DIM)).astype(np.float64)
    digest = hashlib.sha256()
    for r in range(REQUESTS):
        q = rng.standard_normal((QUERIES, DIM))
        cand = passages[(r * 37) % 7 * CANDIDATES:(r * 37) % 7 * CANDIDATES + CANDIDATES]
        scores = q @ cand.T
        top = np.argsort(-scores, axis=1, kind="stable")[:, :TOP]
        digest.update(top.astype(np.int32).tobytes())
    print(digest.hexdigest())


if __name__ == "__main__":
    main()
