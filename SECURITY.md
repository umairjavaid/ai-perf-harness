# Security

## Report a problem

Please do not open a public issue for a security problem. Use **Report a vulnerability** on the repository's Security tab (GitHub private vulnerability reporting). Say which version or commit, what you ran, and what happened. Only the latest version on `main` gets fixes.

Useful reports: a command that passes the live-change, heavy-job or approval gate and should not; a way for the agent to confirm its own SLO or approval; a change to a verdict or ledger that `perfctl verify` does not notice; a path that makes perfctl write or restore outside the project.

## What the safety features are

The hooks and gates keep an honest agent inside the method and stop common accidents. They are not a sandbox:

- They read commands. They cannot see inside a program the agent wrote and then runs. README, "What the hooks cannot stop", lists the known gaps.
- The integrity chain in `.perf/` is evidence, not a lock.
- Recipes run your commands with your permissions. They get only a part of your environment, without logins and keys, but a program can still read your files.

Keep Claude Code's permission prompts on. For untrusted code use a separate machine or VM without production credentials.

`perfctl session --isolated` (experimental) contains a whole session with Claude Code's [sandbox runtime](https://github.com/anthropics/sandbox-runtime), a beta: files, network, processes, logins and memory. It tries the escapes first and does not start when a limit is missing. What it leaves open: a job can read Claude's own login and send data to the hosts you allow, everything in the project can be changed, a GPU shares its driver with the host, and it has not been tried with a real GPU.

## What is stored

Everything stays on your machine. perfctl sends nothing anywhere. `.perf/` can hold commands, file paths, hostnames, copies of project files (`snapshots/`) and program results (`outputs/`): `snapshots/`, `outputs/` and `profiles/` are git-ignored, but check the rest before you publish it. `~/.aiperf/experience.jsonl` keeps judged results across projects; set `AIPERF_MEMORY_DIR` per client.
