---
name: symptom-tables
description: What to measure first for a symptom, and what the result means. Use when something is slow, costly or failing and the cause is not known.
disable-model-invocation: true
---

# From symptom to first measurement

`perfctl scenario` lists the known situations across the stack: training, distributed jobs, serving, kernels, memory, storage, containers, hosts, failures and cost. It needs no mission and changes nothing.

1. Read the list and choose the entry closest to what you see. `perfctl scenario <id>` prints its card: the first cheap measurement, how the result separates the causes, the kind of fix, the proof, and the one agent to call if you are stuck.
2. Take that measurement. A card lists candidates. The measurement decides, never the card.
3. Nothing fits, or two entries fit equally: `perfctl scenario general`. It is the method for any problem.

When the measurement contradicts the card, follow the measurement. After every accepted change the largest part is a different one, so choose again.

## Everything idle, yet slow: which wait is it

Stack samples name the line that waits. For system calls, `strace -f -r -T -p <pid>` shows how long each one took, and `strace -f -c -w -e trace=futex -p <pid>` adds up waiting (without `-w` it counts CPU time). strace slows the program, so do not time with it.

- **The same round length each time** (100 ms, 1 s): a timer, poll interval, batch delay or timeout. Search the code and the settings for that number and change its owner. A longer timeout in the caller only hides it.
- **Many attempts for one request, or gaps that do not grow**: retries. Retry in one layer only, since layers multiply, with a cap and growing, randomised pauses, and only requests that are safe to repeat.
- **Waits in connect or a TLS handshake**: `curl -s -o /dev/null -w '%{num_connects} %{time_connect} %{time_total}\n' URL` shows what a new connection costs. Keep one pooled client instead of one connection per request.
- **Many threads in the same lock acquire**: one holder blocks the rest. Take I/O and logging out of the locked part, or split the lock. Idle threads that wait for work also sit in futex, so the stack decides, not the futex time.

## Signs in production telemetry (what `/perf-regression` and `/perf-incident` look for)

GPU activity under 50% for a long time; KV cache preemptions that keep coming; p99 above its target for 5 minutes; prefix hit rate down more than 20% from one day to the next; any out-of-memory error; clocks below base under load; XID or ECC errors. These numbers are starting points: replace them with the service's own normal values.
