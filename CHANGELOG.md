# Changelog

## Unreleased

## 0.3.0-beta.1 (2026-12-24)

First public beta. Checked with unit tests, labelled cases, CPU workloads and one laptop GPU. Not yet run on a datacenter GPU, a multi-GPU job, a TPU, an AMD GPU or an edge device, and not yet shown to beat Claude Code without it: see `docs/VALIDATION.md`.

### Changed
- Every agent now receives its skills, the hand-off rules and the resolved path of the engine. Before, subagents got none of them (`tests/test_agent_context.py` checks what an agent really receives).
- The Bash hook applies the Edit hook's rules to shell writes: `sed -i`, redirects, `tee`, `cp`, `patch`, inline Python and similar need an open contract, also after `cd` or through a variable (`scripts/aiperf/shellwrite.py`).
- The live-change gate also stops `docker restart|stop|rm -f`, compose changes, `kubectl exec` of anything but a read, AWS, Google Cloud and Azure changes, and `git push`. Containers the mission starts are exempt when named `aiperf-*`. Quoted text that only mentions such a command (a note, a commit message) is not refused.
- Notebook edits go through the same gate as other edits.
- The Stop hook is on in the default `standard` profile: in an active mission a turn cannot end while a contract waits for its verdict. Set `AIPERF_HOOK_PROFILE=minimal` to turn it off. `strict` now equals `standard`. (D-010)

### Added
- MIT license, CONTRIBUTING and SECURITY.
- Skills for LoRA serving, structured output, RL post-training, cloud fabrics and accelerators (EFA, Trainium, Gaudi), agent and retrieval workloads, and CPU inference. All outside the book and not yet validated on real deployments.
- Snapshots and automatic undo: perfctl copies the project's files when a contract opens and when the after run starts, and a `reject` puts them back. Later edits are never overwritten and nothing is deleted (`perfctl snapshot`, `verdict --keep-changes`).
- Output comparison: a recipe's `outputs` names the result file and the tolerance; a faster program with another answer is rejected (`output_match`).
- `perfctl capture-pair`: alternating before and after runs, so slow drift cannot pass for a gain.
- Tamper evidence for protected mission files (ledgers, verdicts, baseline, approvals, inventory): every perfctl write is recorded in a hash-chained `.perf/integrity.jsonl`; `perfctl verify` reports changes made outside perfctl; `perfctl verdict` refuses until a human runs `perfctl verify --accept --by NAME --reason "..."`.
- `.perf/audit.jsonl`: every hook refusal, with the hook, tool, input and reason. `perfctl status` shows the count.
- Eval cases for the integrity refusals and the human-only accept.
