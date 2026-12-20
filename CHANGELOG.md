# Changelog

## Unreleased

### Changed
- The Stop hook is on in the default `standard` profile: in an active mission a turn cannot end while a contract waits for its verdict. Set `AIPERF_HOOK_PROFILE=minimal` to turn it off. `strict` now equals `standard`. (D-010)

### Added
- Tamper evidence for protected mission files (ledgers, verdicts, baseline, approvals, inventory): every perfctl write is recorded in a hash-chained `.perf/integrity.jsonl`; `perfctl verify` reports changes made outside perfctl; `perfctl verdict` refuses until a human runs `perfctl verify --accept --by NAME --reason "..."`.
- `.perf/audit.jsonl`: every hook refusal, with the hook, tool, input and reason. `perfctl status` shows the count.
- Eval cases for the integrity refusals and the human-only accept; the eval ratchet now covers all 257 cases on main.
