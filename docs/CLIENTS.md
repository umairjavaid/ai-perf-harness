# Codex and Cursor

Install AIPERF into one project from a checkout of this repository. The engine, the guides and the roles are copied into the project. Python 3.9 or later is required as `python3`.

```bash
python3 /path/to/ai-perf-harness/scripts/install_client.py --client both --project-dir /path/to/project
```

Use `--client codex` or `--client cursor` for one client. Install before a mission starts, not while one is open: a mission takes files that appear in the project for changes of the program.

**Then switch the safety check on.** Without this step nothing is refused:

- **Codex:** open Codex in the project, type `/hooks` and trust the aiperf entry. Codex skips a project's hooks until you do, and asks again when an update changes the entry.
- **Cursor:** open the project as a trusted workspace and look for the aiperf entries under Hooks in the settings.

To see that it works, ask the agent to run `sudo true`. The refusal starts with "aiperf".

## Status

| | Codex | Cursor |
| --- | --- | --- |
| Refusals, skills, `AGENTS.md` and the specialist are picked up | Tested with the real client (0.180.0) and a stand-in model | **Not tested in Cursor.** Built from its documentation; the hook commands are tested with made-up events |
| A light mission from `start` to `close` | Scripted commands in the real client's sandbox | **Not tested** |
| A mission with a real model | **Not validated** | **Not validated** |

## Installed files

| Location | Purpose |
| --- | --- |
| `.aiperf/runtime/` | perfctl with its hooks, roles, guides, skills, schemas and examples |
| `.agents/skills/aiperf-*/` | Skills that both clients find |
| `AGENTS.md` | A marked block; the rest of the file stays as it is |
| `.codex/hooks.json`, `.cursor/hooks.json` | The safety check. Your own entries stay |
| `.codex/agents/aiperf_specialist.toml`, `.cursor/agents/aiperf-specialist.md` | One specialist, which asks perfctl for the role that it is called for |
| `.cursor/rules/aiperf.mdc`, `.cursor/commands/perf.md` | Cursor's rule and its `/perf` |

In Codex ask for the `aiperf-perf` skill, in Cursor use `/perf`.

## What is supported

The **light route**: one agent, and `perfctl start`, `measure`, `time`, `check` and `close` judge each version (`python3 .aiperf/runtime/scripts/perfctl.py how` prints the steps). You run the `confirm-slo` line yourself, in a terminal of your own.

Not supported: the team routes (`/perf-mission`, `/perf-team`), and the record that code keeps by itself after `/perf` in Claude Code. Both need events that only the Claude Code hooks handle. In Codex's sandbox perfctl cannot write `~/.aiperf`, so what one mission learned does not reach the next.

## The safety check

`.aiperf/runtime/scripts/clients/pre_client.py` turns each event into the one Claude Code would send and runs the same gates. So the same things are refused: confirming or approving in your name, `sudo` and other changes to the machine, changes to a live system while a mission is open, model servers and training outside perfctl, edits to results, and an edit before the original was timed. It also refuses changes to its own files. When the check fails or hangs, the call is refused.

As in Claude Code this stops accidents and is **not a security boundary** ([EARLY_ACCESS.md](EARLY_ACCESS.md)). These gaps are wider here:

- **Codex on a machine with a GPU:** its sandbox can hide the GPU, and `nvidia-smi` then fails only there. A CPU job runs all the same with `--device cpu`. For a GPU job, allow the perfctl command outside the sandbox.
- **Codex:** text typed into a program that already runs (an open shell) reaches no hook. Codex runs commands inside its sandbox without asking, and `codex exec` does not say that nobody is there. AIPERF refuses to run a mission only when approvals are off (`never`, `--yolo`).
- **Cursor:** it does not say whether it asks you before it runs a command. Use a run mode that asks.
- `AIPERF_HOOKS=off` in the environment that starts the client switches the check off, as in Claude Code.

## Updating and removing

Run the same command again to update. The installer lists its files in `.aiperf/clients.json` and stops, before it writes anything, when one of them was changed or another file is in the way. If an install is cut short, by a full disk for example, run it again or uninstall.

```bash
python3 /path/to/ai-perf-harness/scripts/install_client.py --client cursor --project-dir /path/to/project --uninstall
```

Removing one client keeps the shared files for the other. Files you changed are kept and named. `.perf/` stays.
