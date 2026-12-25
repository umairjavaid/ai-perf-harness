# A small PyTorch text generator

Experimental: PyTorch programs are not part of the supported scope yet. For a first try, take [the log report](../first_run/README.md).

`generate.py` loads a small GPT and continues eight prompts, 120 characters each. It is written the way many first versions are, and it is slower than it has to be. It always picks the most likely next character, so a correct speedup gives exactly the same text.

The model is trained on your machine from the source code of Python's own library, in about a minute. It is tiny and its text is mostly nonsense. That does not matter here: the work is that of a real model.

You need PyTorch (the CPU build is enough), about 1 GB of free memory, and 2 or more cores.

## With Claude

Copy only the two programs, so that Claude does not see the prepared answers in `versions/`:

```bash
mkdir ~/pytorch-text && cd ~/pytorch-text
curl -O https://raw.githubusercontent.com/umairjavaid/ai-perf-harness/v0.3.0-beta.1/examples/pytorch_text/train.py
curl -O https://raw.githubusercontent.com/umairjavaid/ai-perf-harness/v0.3.0-beta.1/examples/pytorch_text/generate.py
python3 train.py
git init -q && git add train.py generate.py && git commit -qm "original"
claude --permission-mode default
> /aiperf:perf "python3 generate.py is slow. Make it faster. out.json must stay exactly the same, and all eight prompts are continued by 120 characters"
```

Confirm the goal when Claude asks. At the end, read `.perf/reports/report.md` and `git diff`.

## Without Claude: see how a mission works

```bash
git clone --branch v0.3.0-beta.1 https://github.com/umairjavaid/ai-perf-harness
python3 ai-perf-harness/examples/pytorch_text/demo.py
```

About four minutes. `--python PY` names another Python that has PyTorch. It works in a new temporary folder and prints where that is.

**Real:** the program, its training, every run and timing, the comparison of the output, and each decision. **Scripted:** the four changes in `versions/`, which Claude would have to find itself, and the confirmation of the goal, which a person gives in a real mission.

Your numbers will differ from [RESULT.md](RESULT.md), and so may a close decision: the last change gains little, and a run may keep it or drop it.
