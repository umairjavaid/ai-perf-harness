# Codex and Cursor

Install project-local AIPERF instructions from a checkout of this repository.
The shared Python engine and playbooks are copied into the target project.
Python 3.9 or later is required.

```bash
python3 /path/to/ai-perf-harness/scripts/install_client.py --client both --project-dir /path/to/project
```

Use `--client codex` or `--client cursor` for a single client. Restart or
reload the client in the target project after installation.

## Installed files

| Location | Purpose |
| --- | --- |
| `.aiperf/runtime/` | Shared perfctl, schemas, and reference playbooks |
| `.agents/skills/aiperf-*/` | Shared discoverable performance skills |
| `AGENTS.md` | A managed instruction block, preserving existing project instructions |
| `.codex/agents/aiperf_*.toml` | Codex specialist definitions |
| `.cursor/agents/aiperf-*.md` | Cursor specialist definitions |
| `.cursor/rules/aiperf.mdc` | Cursor performance rule |
| `.cursor/commands/perf.md` | Cursor `/perf` entry point |

Codex users can request the `aiperf-perf` skill. Cursor users can use
`/perf` or request the same skill. Ask for a named specialist when useful.
Client support for custom agents depends on the installed client version.

## Supported workflow

The adapters target the light mission route. From the target project root,
`python3 .aiperf/runtime/scripts/perfctl.py --help` lists engine commands.
The skill guides the agent through goal confirmation, measurement, a change,
comparison and reporting. The user runs the confirmation command shown by
`perfctl start`.

The specialist definitions provide domain instructions for native delegation.
The adapters do not reproduce Claude Code's automatic lifecycle records or
full-team orchestration integration. Full-team missions that require those
records are unsupported. Do not treat a native subagent response as a recorded
AIPERF delegation. Client behavior and end-to-end model quality still need
validation in each client.

## Updating and removing

Run the same install command to update generated files. The installer tracks
its files in `.aiperf/clients.json` and refuses to overwrite modified or
conflicting files during installation. Move conflicting files before retrying.

```bash
python3 /path/to/ai-perf-harness/scripts/install_client.py --client cursor --project-dir /path/to/project --uninstall
```

Uninstalling one client keeps shared files for the other. Modified installed
files are retained and reported during uninstall. Mission records in
`.perf/` are left in place.
