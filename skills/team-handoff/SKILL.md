---
name: team-handoff
description: Writing a request to another team (infra, platform, kernel, network, storage, data, serving, product, security, a vendor) when the cause is outside what the mission may change - the exact ask, the owner, evidence quoted from registered profiles and captured runs, risk, rollback and deadline, checked by `perfctl handoff`. Use when a confirmed cause needs someone else to act, and for approval requests to the human.
---

# Hand-offs to other teams

Many real bottlenecks are not the mission's to fix: a NIC on the slow path, a driver the platform team owns, a kernel in
another team's library, a node pool someone else sizes. The mission's result then depends on a request that another
person reads quickly and acts on. A good request is short, exact and provable.

## The request

Write it as JSON (schema: `${CLAUDE_PLUGIN_ROOT}/schemas/handoff.schema.json`) and check it:

```bash
perfctl handoff check .perf/handoffs/draft-network.json   # refuses, with the reasons, until it is sound
perfctl handoff write .perf/handoffs/draft-network.json   # records it as .perf/handoffs/NNN-network.md for the human to send
```

| Field | What goes in it |
| --- | --- |
| `to` | the team: infra, platform, kernel, network, storage, data, serving, product, security, vendor, other |
| `summary` | one line: what was found and what it costs ("all-reduce takes 38% of each step on the TCP path") |
| `ask` | exactly what they should do, as a sentence they can act on ("move the job to the 400G NIC nodes and confirm NCCL uses IB") |
| `owner` | who should act (a team or a role, never a guess at a person) |
| `evidence` | each claim with `source` (a path under `.perf/`) and `quote` (text that is in that source) |
| `risk` | what could go wrong if they do it |
| `rollback` | how to undo it |
| `deadline` | a date (YYYY-MM-DD) or `none` |

`perfctl handoff` refuses a request whose evidence is not an artifact perfctl produced (a profile registered by
`perfctl profile`, a run from `perfctl capture`, a recorded verdict, the ledger, the baseline, the inventory), whose
quote is not in that artifact, or that lacks an ask, owner, rollback or deadline. Never cite a file you wrote yourself,
and never round or restate a number in the quote: copy it from the source.

## Writing for the reader

- Lead with the ask and what it gets them, not with how the problem was found.
- One request per team and per cause. Do not bundle unrelated asks.
- Use the other team's words (their system names, their metrics), and say what you already ruled out in one line.
- Say what you will measure after they act, so they know how success is judged.
- `approval_request` (kind) uses the same format for a live change the human must approve; Guardrails & Governance
  writes it, and the human still approves with `perfctl approve`.

perfctl never sends anything. The human reads `.perf/handoffs/NNN-<team>.md` and sends it, so a request that reaches
another team has always passed a person.
