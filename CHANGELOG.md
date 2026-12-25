# Changelog

## Unreleased

### Changed
- Help on a human-only command (`perfctl confirm-slo --help`) passes the Bash gate. Refusals of human-only commands name that reason once, say that nothing in the line ran, and say so when the goal is already confirmed.
- The Stop hook asks once, per confirmation, to run `perfctl next` when Claude ends its turn after the user confirmed the goal and before any change was judged.
- Preflight reports a script that is not in the recipe's `cwd`, with the folder it looked in. `perfctl capture --help` shows a whole recipe, and `schemas/recipe.schema.json` lists every field.
- Less text in every request: shorter agent and skill descriptions, no second copy of the agent list in a manual install, and `/perf` holds the whole quick loop, so a one-machine mission no longer reads `/perf-mission`.
- A manual install names agents without the plugin prefix in commands and rules.
- A performance request in plain words, with no mission open, now adds a note that points Claude to `/perf` (`UserPromptSubmit` hook, `scripts/aiperf/intent.py`); the session-start line says the same. Before, Claude could edit the project with no goal, baseline or profile.
- While a mission is open and its goal is not confirmed, or changed after the user confirmed it, project files cannot be edited. Before, changing the goal or budget switched the edit gate off. `perfctl pause` (human only) lifts it.
- Every agent now receives its skills, the hand-off rules and the resolved path of the engine. Before, subagents got none of them (`tests/test_agent_context.py` checks what an agent really receives).
- The Bash hook applies the Edit hook's rules to shell writes: `sed -i`, redirects, `tee`, `cp`, `patch`, inline Python and similar need an open contract, also after `cd` or through a variable (`scripts/aiperf/shellwrite.py`).
- The live-change gate also stops `docker restart|stop|rm -f`, compose changes, `kubectl exec` of anything but a read, AWS, Google Cloud and Azure changes, and `git push`. Containers the mission starts are exempt when named `aiperf-*`. Quoted text that only mentions such a command (a note, a commit message) is not refused.
- Notebook edits go through the same gate as other edits.
- The Stop hook is on in the default `standard` profile: in an active mission a turn cannot end while a contract waits for its verdict. Set `AIPERF_HOOK_PROFILE=minimal` to turn it off. `strict` now equals `standard`. (D-010)

### Added
- Flag `mission_gate` (off by default): after a performance request, the first project edit without a mission is refused once.
- MIT license, CONTRIBUTING and SECURITY.
- Skills for LoRA serving, structured output, RL post-training, cloud fabrics and accelerators (EFA, Trainium, Gaudi), agent and retrieval workloads, and CPU inference. All outside the book and not yet validated on real deployments.
- Snapshots and automatic undo: perfctl copies the project's files when a contract opens and when the after run starts, and a `reject` puts them back. Later edits are never overwritten and nothing is deleted (`perfctl snapshot`, `verdict --keep-changes`).
- Output comparison: a recipe's `outputs` names the result file and the tolerance; a faster program with another answer is rejected (`output_match`).
- `perfctl capture-pair`: alternating before and after runs, so slow drift cannot pass for a gain.
- Tamper evidence for protected mission files (ledgers, verdicts, baseline, approvals, inventory): every perfctl write is recorded in a hash-chained `.perf/integrity.jsonl`; `perfctl verify` reports changes made outside perfctl; `perfctl verdict` refuses until a human runs `perfctl verify --accept --by NAME --reason "..."`.
- `.perf/audit.jsonl`: every hook refusal, with the hook, tool, input and reason. `perfctl status` shows the count.
- Eval cases for the integrity refusals and the human-only accept.
