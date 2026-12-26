# Install, update and uninstall

## Install

You need Linux, `python3` 3.9 or later, git, and Claude Code 2.1.295 or later. On a machine without `python3`, the hooks refuse every Bash command and edit, so check first:

```bash
python3 --version && claude --version
claude plugin marketplace add umairjavaid/ai-perf-harness#v0.3.0-beta.1
claude plugin install aiperf@aiperf
```

`#v0.3.0-beta.1` pins this release. Start a new session afterwards. `claude plugin list` should show `aiperf@aiperf`, version 0.3.0-beta.1, enabled.

To have it in one project only, add `--scope local` to the install command.

## Update

Uninstall as below, then install again with the new version in place of `v0.3.0-beta.1`. Your records in `.perf/` stay. A beta may not read the mission of an older one: finish or close open missions first.

## Uninstall

```bash
claude plugin uninstall aiperf@aiperf
claude plugin marketplace remove aiperf
```

If you installed with `--scope local`, add it here too. This removes the hooks, agents, skills and settings. Claude Code marks its own cached copy as unused and may keep it for a while; it is not loaded.

Your records stay until you delete them: `.perf/` in each project, `~/.aiperf` and `~/.cache/aiperf`.

## Manual install

For a machine where you cannot use plugins, or to change AIPERF itself:

```bash
git clone --branch v0.3.0-beta.1 https://github.com/umairjavaid/ai-perf-harness
python3 ai-perf-harness/scripts/install.py --target project --project-dir /path/to/your/project
```

Here the commands have no prefix (`/perf`), and `perfctl` is put in `~/.local/bin`. Do not combine it with the plugin: every hook would run twice.

To remove it, run the same command with `--uninstall`. It deletes the files it installed, its hooks and its settings. Files you changed are kept and named.
