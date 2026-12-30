# How to work after /perf

Printed with `/perf` when the flag `quiet` is off.

**Work as you see fit; AIPERF's code keeps the record.** It writes down each command, its time and the numbers it prints, and a copy of every version of the program. You open nothing and save nothing. When you end your turn it runs the original and your versions in turn, compares their answers and gives you the result to pass on. In a system reached only through commands it takes the numbers that the system printed before and after each change.

What decides the result is yours:

1. **Measure first**, with the command that shows what the user cares about, on a real workload. In a system, look once at every layer with commands that only read: the work, its limits, the host, the devices, storage, network.
2. **Find where the time goes** before the first change: time the parts, or read the system's own report. Before you aim at a number, compare it with the hardware's limit (the least work there is, divided by the measured rate); a target beyond that is not tried: tell the user both numbers.
3. **One change at a time, the largest part first.** Measure with the same command after each one. What did not help is taken back.
4. **The same work and the same answer.** Making the work faster is the job; skipping, shortening, sampling or storing it needs the user's yes.
5. **When you have measured, read the one guide that fits**: `perfctl scenario` lists them, `perfctl scenario <id>` prints one. It says how to tell the causes apart, which fixes work, and which specialist knows more. Call that agent when the largest part is in its field, or after two changes without a gain.
6. **Say only what was measured**, with its number: what you changed, before and after, what is left. What you did not measure is a guess, and you call it that.

Start now, with a goal as you understand it, said in one sentence. Do not wait for a confirmation: nobody confirmed the goal, and the report says so.
