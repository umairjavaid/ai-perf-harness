"""Pre/post-processing worker: a thread pool handles requests; each builds response chunks of varying size
(tokens, image tiles, JSON pieces) and returns a small summary."""
import hashlib
from concurrent.futures import ThreadPoolExecutor

WORKERS, REQUESTS = 32, 30000


def handle(i):
    parts = [bytes(1000 + (i * 37 + j * 101) % 9000) for j in range(300)]
    return sum(len(p) for p in parts[::50])


def main():
    with ThreadPoolExecutor(WORKERS) as ex:
        total = sum(ex.map(handle, range(REQUESTS)))
    print(hashlib.sha256(str(total).encode()).hexdigest())


if __name__ == "__main__":
    main()
