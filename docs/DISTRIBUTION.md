# How to publish the Early Access

Status: recommendation, 2026-12-25. The owner decides. Nothing here has been done.

## What the history holds

Checked on the whole history of `main` and the branches fetched here, with 46 pull requests:

- **Keys:** none. The four matches are made-up keys in a test.
- **Hidden evaluation material:** no holdout key or text, and no name of an unseen case.
- **Benchmark answers:** the cases **and worked solutions** of ten benchmark cases, 5 on the CPU and 5 on a GPU, plus about 125 files of old run records. The benchmark repository still uses all ten, and the running comparison uses the five CPU ones.
- **Other:** the owner's e-mail address in 39 commits, and pull requests that discuss flaws in detail.

The current files hold no solutions, and the leak check of the benchmark repository finds nothing in them.

## A. Make this repository public

- For: one repository, one command, nothing to keep in step, the full history is open.
- Against: anyone, and any later model trained on public code, can read the answers to cases still used to judge AIPERF. That cannot be taken back. Removing them means rewriting history or replacing ten cases. The repository was public until the evening of 2026-12-25, so some exposure has already happened; staying private stops more of it.

## B. A clean public repository (recommended)

A new public repository holds the files of the approved release as one commit, and later one commit per release. This repository stays private with its history.

- For: users get exactly the tested files. The answers, the run records and the pull requests stay private. It can be undone at any time, and needs no rewriting.
- Against: two repositories. Changes from outside are applied here first and go out with the next release. The public history starts at the release.

**Why B:** its cost is a small step per release. The cost of A cannot be undone, and it falls on the one thing the project still has to prove: that AIPERF helps.

## Steps for B, after the owner's yes

1. The owner chooses the name. `umairjavaid/aiperf` is suggested.
2. Replace `umairjavaid/ai-perf-harness` with that name in the documents, manifests, forms and schemas, and run every check again.
3. Export the approved commit: `git archive <commit> | tar x -C <new folder>`, then one commit there. Run the tests and an install from that folder.
4. Create the repository as private, push, and look through it once more. Then the owner makes it public and turns on private vulnerability reporting.
5. Tag `v0.3.0-beta.1` there, publish it as a pre-release, and install it once from GitHub on a clean machine before inviting anyone.

`umairjavaid/aiperf-bench` stays private in both cases.
