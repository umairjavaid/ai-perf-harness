# First run: a log report in plain Python

`report.py` reads 300,000 lines of a web server log and writes a summary per page to `report.json`. It takes about six seconds, and much of that is waste **that was put there on purpose**. The same input always gives the same file, so a correct speedup changes nothing in it.

You need Python 3.9 or later and nothing else.

## With Claude

Copy only the two programs, so that Claude does not see the prepared answers in `versions/`:

```bash
mkdir ~/first-run && cd ~/first-run
curl -O https://raw.githubusercontent.com/umairjavaid/ai-perf-harness/v0.3.0-beta.1/examples/first_run/make_log.py
curl -O https://raw.githubusercontent.com/umairjavaid/ai-perf-harness/v0.3.0-beta.1/examples/first_run/report.py
python3 make_log.py
git init -q && git add make_log.py report.py && git commit -qm "original"
claude --permission-mode default
> /aiperf:perf "python3 report.py is slow. Make it faster. report.json must stay exactly the same, and every request in access.log must be read"
```

Confirm the goal when Claude asks. At the end, read `.perf/reports/report.md` and `git diff`.

## Without Claude: see how a mission works

```bash
git clone --branch v0.3.0-beta.1 https://github.com/umairjavaid/ai-perf-harness
python3 ai-perf-harness/examples/first_run/demo.py
```

About two minutes. It works in a new temporary folder and prints where that is.

**Real:** the program, every run and timing, the comparison of the output, and each decision. **Scripted:** the five changes in `versions/`, which Claude would have to find itself, and the confirmation of the goal, which a person gives in a real mission. One change is wrong on purpose: it is faster and gives another answer, so AIPERF drops it and puts the best version back.

[RESULT.md](RESULT.md) has the report of one run. Your numbers will differ.

## Next

[A small PyTorch text generator](../pytorch_text/README.md) is closer to real AI work. It needs PyTorch and belongs to the experimental part. `examples/demo_mission.py` is something else: it shows the team route with **made-up numbers** and measures nothing.
