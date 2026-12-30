# The automated audit

Owner: the harness maintainers (CODEOWNERS when there is one). Decision: D-030. Roadmap: AUD-1.

It checks, on every pull request and every push (`.github/workflows/audit.yml`), that the optimisation workflow still does what
it promises, and that the tests which say so would notice if it stopped.

| Command | What it does | Time on a 4-core machine |
| --- | --- | --- |
| `python3 audit/run.py contracts` | runs every test named in `invariants.json`; fails if one is missing, cannot load, holds no test, is skipped or fails | about 3 minutes |
| `python3 audit/run.py mutants` | applies each mutant in `mutants.json` (one gate weakened) to a copy of the repository and runs its tests; fails if they all pass, or if the mutant no longer applies or breaks the file's syntax | about 2 minutes |
| `python3 audit/run.py mutants --only <id>` | one mutant, while working on it | seconds |

The full test suite (`.github/workflows/ci.yml`) still runs on every change too; the audit is the part that names which promise broke.

## Invariants

| Id | Promise |
| --- | --- |
| DELEG | a method role counts for a verdict only when its agent finished with an answer, from aiperf, after the last verdict |
| HOOKS | every hook is registered by plugin and installer on an event and tool the client sends; a gate that fails refuses |
| GATES | no project change without a confirmed goal and an open contract; no stop with a contract open; state files stay perfctl's |
| PRIO | a contract targets a share profiled on the current version, claims the measured share, and goes after the largest first or says why |
| VERIFY | no accept without a passed answer check or a recorded waiver; a faster wrong answer is rejected; weak evidence is void or suspicious |
| ROLLBACK | a reject puts the files back; a damaged copy is refused; an interrupted verdict is finished or undone and never counted twice |
| ROUTE | the light route stays light for simple work; the record, not machine size alone, calls for a specialist or the team |
| LOOP | a rejected idea is not retried in the same context; oscillation and void loops stop; identical repeat delegations are refused |
| DEVICE | beside a GPU that cannot be used, a program that may need it never runs on the CPU without a person's yes, which holds for one mission, and a run that reaches for the GPU does not count; a CPU job is not held up |
| AUDIT | the audit cannot give a false green: its runner and its workflow file are tested, and each has a mutant |

## When it fails

Each line names the invariant, what is wrong, and the test or mutant. For example:

    PRIO: mutant prio-order survived: a much larger measured share may be passed over without a reason. every test passed with
    the gate weakened. Tests run: test_audit_priorities. Add a test that fails when this happens

- **A test fails:** the change broke the promise. Fix the change, not the test. Never relabel an eval case to make it pass.
- **A test is missing or renamed:** restore it, or name its replacement in `invariants.json` in the same pull request.
- **A test is skipped:** a skipped test protects nothing. Critical tests must run without GPUs, Docker or extra tools.
- **A mutant survived:** add a test that fails when the gate is weakened that way.
- **A mutant no longer applies:** the code it weakens moved. Point the mutant at its new place.

## What it does not cover

Deterministic and simulated only. No model is called and no hardware is used.

- **The real client.** Hook payload shapes come from Claude Code 2.1.358 driven by a stand-in model (`tests/client/`), recorded
  on 2026-12-26. A newer client could change them; run `tests/client/record_hooks.py` again to check (needs `claude`, no account).
- **Skills.** A hook cannot see whether an agent read its skill. The audit checks that skills stay wired into the agents
  (`tests/test_agent_context.py` in the full suite), not that they were used.
- **Whether an answer is right.** A finished agent's answer is counted when it has 20 characters or more; its content is not judged.
- **Tokens.** Claude Code gives hooks no token counts. `perfctl delegations` counts characters in and out, and repeated requests.
- **GPUs, clusters, edge devices.** Simulated with recorded output; see `docs/VALIDATION.md`.
- **Merge blocking.** CI shows the failure; GitHub blocks the merge only when `audit / contracts (3.9)`, `audit / contracts (3.12)`
  and `audit / mutants` are required status checks for `main` (repository Settings, Branches or Rules). That setting is the owner's.
