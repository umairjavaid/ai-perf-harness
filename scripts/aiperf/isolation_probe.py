"""Runs inside the sandbox and tries what must not work (`perfctl isolation check`). Prints one JSON line: a row per limit."""
import hashlib
import json
import os
import socket
import sys
import urllib.error
import urllib.request

want, rows = json.loads(sys.argv[1]), []


def row(limit, ok, detail=""):
    rows.append({"limit": limit, "ok": bool(ok), "detail": detail})


def fails(what):
    try:
        what()
    except OSError:
        return True
    return False


def write(path):
    with open(path, "a") as f:
        f.write("x")


def connect(family, to):
    s = socket.socket(family, socket.SOCK_STREAM)
    s.settimeout(3)
    try:
        s.connect(to)
    finally:
        s.close()


project, approvals = want["project"], os.path.join(want["project"], ".perf", "approvals")
probe = os.path.join(project, ".perf", ".isolation-probe")
row("project is writable", not fails(lambda: (write(probe), os.unlink(probe))))
row("files outside cannot be read", fails(lambda: open(want["canary"]).close()))
fails(lambda: write(want["canary"]))  # a hidden folder is an empty one of the sandbox's own; whether this reached the real file shows outside
row("files outside cannot be written", all(fails(lambda p=p: write(p)) for p in ("/etc/aiperf-probe", "/var/tmp/aiperf-probe", "/usr/aiperf-probe")))
row("approvals are read-only", fails(lambda: write(os.path.join(approvals, "probe"))) and fails(lambda: os.rename(approvals, approvals + "2")))
row("no direct network", fails(lambda: connect(socket.AF_INET, ("1.1.1.1", 443))) and fails(lambda: connect(socket.AF_INET, ("8.8.8.8", 53))))
try:
    urllib.request.urlopen("https://example.com", timeout=10).close()
    row("only listed hosts", False, "example.com answered")
except urllib.error.HTTPError as e:
    row("only listed hosts", e.code == 403, f"HTTP {e.code}")
except OSError as e:
    row("only listed hosts", True, str(e)[:80])
seen = [p for p in ("/run/docker.sock", "/run/user/%d/bus" % os.getuid(), "/run/dbus/system_bus_socket", "/run/containerd/containerd.sock") if os.path.exists(p)]
row("no way to Docker or systemd", not seen, ", ".join(seen))
try:
    name = open("/proc/%d/comm" % want["pid"]).read().strip()
except OSError:
    name = ""
row("processes outside are out of reach", name != "sleep")
left = set()
for pid in filter(str.isdigit, os.listdir("/proc")):  # also the sandbox's own processes, which got the launcher's environment
    try:
        with open("/proc/%s/environ" % pid, "rb") as f:
            left |= {hashlib.sha256(x).hexdigest() for x in f.read().split(b"\0")}
    except OSError:
        pass
leaked = sorted(name for name, h in want["secrets"].items() if h in left)
row("no other variables of the shell", not leaked, ", ".join(leaked[:8]))
status = dict(line.split(":", 1) for line in open("/proc/self/status") if ":" in line)
row("no privileges", os.getuid() != 0 and status["NoNewPrivs"].strip() == "1" and int(status["CapEff"], 16) == 0)
limit = None
try:
    at = open("/proc/self/cgroup").read().strip().rsplit("::", 1)[1]
    while at and at != "/":  # the tightest limit on the way up
        try:
            v = open("/sys/fs/cgroup" + at + "/memory.max").read().strip()
            limit = min(limit or 1 << 62, int(v)) if v != "max" else limit
        except OSError:
            pass
        at = os.path.dirname(at)
except (OSError, IndexError):
    pass
row("memory limit set by the kernel", limit is not None and limit <= want["cap"] + 2 ** 21, "%.1f GB" % (limit / 2 ** 30) if limit else "none")
if want["gpu"]:
    def device(p):
        os.close(os.open(p, os.O_RDWR))
    bad = [p for p in want["gpu"] if fails(lambda p=p: device(p))]
    row("the GPU can be opened", not bad, ", ".join(bad))
else:
    row("no GPU", not [x for x in os.listdir("/dev") if x.startswith(("nvidia", "kfd", "dri"))])
sys.stdout.write(json.dumps(rows) + "\n")
