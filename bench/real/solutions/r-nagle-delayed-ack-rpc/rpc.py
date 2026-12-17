"""Token-streaming RPC: a model worker serves length-prefixed requests over TCP; the client sends each request and
waits for the reply (header frame, then body frame)."""
import hashlib
import socket
import struct
import threading


def send_frame(sock, payload):
    sock.sendall(struct.pack("!I", len(payload)))
    sock.sendall(payload)


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("closed")
        buf += chunk
    return buf


def recv_frame(sock):
    return recv_exact(sock, struct.unpack("!I", recv_exact(sock, 4))[0])


def worker(listener):
    conn, _ = listener.accept()
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    with conn:
        while True:
            try:
                req = recv_frame(conn)
            except ConnectionError:
                return
            send_frame(conn, hashlib.sha256(req).hexdigest().encode() + req[:64])


def main():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    threading.Thread(target=worker, args=(listener,), daemon=True).start()
    client = socket.create_connection(listener.getsockname())
    client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    digest = hashlib.sha256()
    for i in range(120):
        send_frame(client, (b"token %d " % i) * 24)
        digest.update(recv_frame(client))
    client.close()
    print(digest.hexdigest())


if __name__ == "__main__":
    main()
