"""Pre/post-processing worker: a thread pool handles requests; each request reads its chunks (tokens, image
tiles, JSON pieces) into fresh buffers, then checksums the assembled response."""
import hashlib
import io
import zlib
from concurrent.futures import ThreadPoolExecutor

WORKERS, REQUESTS = 32, 20000
PAYLOAD = bytes(range(256)) * 40  # 10 KB of request data


def handle(i):
    src = io.BytesIO(PAYLOAD)
    chunks = []
    for j in range(300):
        buf = bytearray(1000 + (i * 37 + j * 101) % 9000)
        src.seek((i + j) % 64)
        src.readinto(buf)
        chunks.append(buf)
    crc = i
    for buf in chunks:  # the response is assembled from all chunks
        at = buf[0] * 131 % (len(buf) - 64)  # where this chunk's fields sit depends on its content
        crc = zlib.crc32(buf[at:at + 64], crc) ^ len(buf)
    return crc


def main():
    with ThreadPoolExecutor(WORKERS) as ex:
        total = 0
        for c in ex.map(handle, range(REQUESTS)):
            total = (total * 31 + c) % (1 << 61)
    print(hashlib.sha256(str(total).encode()).hexdigest())


if __name__ == "__main__":
    main()
