# How to publish the Early Access

Status: decided by the owner on 2026-12-25: **A, make this repository public** at the release (D-028). The owner made it public on 2026-12-26, before the release, while the release candidate was still being tested.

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

## B. A clean public repository (was recommended, not chosen)

A new public repository holds the files of the approved release as one commit, and later one commit per release. This repository stays private with its history.

- For: users get exactly the tested files. The answers, the run records and the pull requests stay private. It can be undone at any time, and needs no rewriting.
- Against: two repositories. Changes from outside are applied here first and go out with the next release. The public history starts at the release.

**Why B was recommended:** its cost is a small step per release. The cost of A cannot be undone, and it falls on the one thing the project still has to prove: that AIPERF helps.

## What A means for the benchmark

From the release on, the ten cases are public with their answers. They stay useful for finding faults, but a result on them is no evidence for a model that may have seen them. Only the unseen cases can be that.

## Steps, after the owner's yes to the release

1. Merge the release pull request and check that every test passed on that commit.
2. The owner makes the repository public (done on 2026-12-26) and turns on private vulnerability reporting (GitHub, Settings).
3. Tag `v0.3.0-beta.1` on that commit and publish it as a pre-release. Then pin the install commands to it again (`#v0.3.0-beta.1` in `README.md`, `docs/INSTALL.md` and `docs/GETTING_STARTED.md`, the tag in the links and `git clone` lines of `docs/INSTALL.md` and `examples/`); they use `main` until the tag exists.
4. Install it once from GitHub in an empty home folder, before inviting anyone.

`umairjavaid/aiperf-bench` stays private.
