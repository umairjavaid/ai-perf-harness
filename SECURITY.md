# Security

## Report a problem

Please do not open a public issue for a security problem. Use **Report a vulnerability** on the repository's Security tab (GitHub private vulnerability reporting). Say which version or commit, what you ran, and what happened. If that button is missing, open an issue that says only "security contact needed", without details. Only the newest release gets fixes.

Useful reports: a command that passes the live-change, heavy-job or approval gate and should not; a way for the agent to confirm its own SLO or approval; a change to a verdict or ledger that `perfctl verify` does not notice; a path that makes perfctl write or restore outside the project.

## What the safety features are

The hooks and gates keep an honest agent inside the method and stop common accidents. They are not a sandbox:

- They read commands. They cannot see inside a program the agent wrote and then runs. [docs/REFERENCE.md](docs/REFERENCE.md), "What the hooks cannot stop", lists the known gaps.
- The integrity chain in `.perf/` is evidence, not a lock.
- Recipes run your commands with your permissions. They get only a part of your environment, without logins and keys, but a program can still read your files.

Early Access does not support unattended runs, untrusted code or machines that reach production. Keep Claude Code's permission prompts on, and use a development machine, a container or a separate user without production credentials. [docs/EARLY_ACCESS.md](docs/EARLY_ACCESS.md) says what each layer stops and what it does not.

## What is stored

Everything stays on your machine. perfctl sends nothing anywhere. `.perf/` can hold commands, file paths, hostnames, copies of project files (`snapshots/`) and program results (`outputs/`): `snapshots/`, `outputs/` and `profiles/` are git-ignored, but check the rest before you publish it. `~/.aiperf/experience.jsonl` keeps judged results across projects; set `AIPERF_MEMORY_DIR` per client.
