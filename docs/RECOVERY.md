# When a mission was interrupted, or not measured alone

Work through this list from the top. In most cases the first step is all you need. `perfctl` stands for `python3 <aiperf folder>/scripts/perfctl.py`, run in your project. Steps marked **you** are refused when Claude runs them.

1. **Run `perfctl next`.** If a verdict was cut off, this command writes the rest of it, puts the files of a rejected change back, and says so. Nothing is recorded twice. It then names the next step.
2. **If the interruption came during a measurement**, no verdict exists yet and your files are as the change left them. Run the same command again. To drop the change on the team route, use `perfctl snapshot diff --iteration N` to see it and `perfctl snapshot restore --iteration N` to put the files back. On the light route, `perfctl use best` puts the best version in place, `perfctl use N` version N and `perfctl use original` the program as it was. This also works after the mission has ended. Files that no version changed stay as they are, and an edit of your own is kept as a copy that the answer names.
3. **Run `perfctl verify`.** "ok" means that the records agree. Otherwise it lists each problem.
4. **If a record is damaged** (a power failure can cut off the last line of a file), look at the file and line that it names. Restore the file from a copy, or remove that one line. The verdict of each iteration is also in `.perf/verdicts/`, so you can see what the line said. **You** decide this; Claude may not edit these files.
5. **If the records disagree or were changed outside perfctl**, compare `.perf/verdicts/NNN.json` with the lines of `.perf/ledger.jsonl` and `.perf/tried.jsonl`. The verdict file is the detailed record.
6. **Accept the files as they stand (you):** `perfctl verify --accept --by <your name> --reason "<what you found>"`. This is recorded for good. It does not repair anything, and it is refused while a record cannot be read. Until then no new verdict is given.

"Not measured: ... is measuring" is not damage. Another mission holds the machine, and the message names its folder, process and start time. Wait for it and run the same command again. A killed command leaves no lock behind.

## What a rollback does not cover

perfctl copies the files that git lists, code or settings files that git ignores one by one, such as `local_settings.py`, the files of submodules (up to 2,000 files and 50 MB), and the program's own folder when git ignores that. Other files (in another ignored folder, a large submodule, another repository inside the project, or an environment such as `.venv`) are copied just before Claude changes them with its edit tools or with a shell command that names them. The rest is not covered:

- **A script that changes such other files.** perfctl sees the script's name, not what it writes. There is no copy, so such a file is not put back. perfctl notices by its size and time that it changed since the original was measured: `check`, `use` and `close` name it under `not_covered`, `use` then says `in_place_except_not_covered` instead of `in_place`, and the report names it too. This holds for packages installed into an ignored environment in the project (`.venv`) as well. A file stays named, also when you put it back by hand. Not noticed: a file that the program itself also wrote while the original was timed, a new file that is neither code nor settings, a new `.json` or `.yaml` file where the program wrote such files while the original was timed (it counts as a result), a change to an environment in a project without git, and anything outside the project. Above 50,000 such files, and for another repository inside the project, perfctl does not look and names the folder.
- **A folder that git ignores and that a command removes or moves**, when it holds more than 100 files, more than 20 MB or a secret. The answers of `check`, `use` and `close` then name it under `not_covered`.
- **A link to a file outside the project**: perfctl notices when that file changed and names it, but does not write outside the project.
- **Files over 10 MB** are noticed but not copied. When one changed, the answer says `not_in_place`, names it, and the command fails.
- **Files that a benchmark run writes itself** count as its results and are not put back.
- **A shell command that works on the whole project folder** (`patch`, `find . -exec`) covers only what perfctl has a copy of already.

Claude may not change a file at all when perfctl could not undo it: a link, a file outside the project that a link in the project leads to, and a file with a password or key that git ignores. You can change these yourself. The hooks do this, so it does not hold with `AIPERF_HOOKS=off` or the profile `minimal`.

## Your own edits during a mission

You may edit files while Claude works. A changed file that none of Claude's calls wrote stays as it is when a version is dropped or put back, and the answer names it under `left_as_they_are` or `changed_by_someone_else`. `perfctl use best --all` takes such files out too. Three limits: an edit you make while one of Claude's shell commands runs counts as Claude's; a file that you both edited is replaced, and your version is kept as a copy (`your_edits_are_kept_in`); and without the hooks every change counts as Claude's.

## What the lock does not cover

perfctl does not isolate a measurement. It keeps other perfctl measurements away, and only these:

- **Windows** is not supported: `perfctl` does not start there, and its lock needs Linux or macOS.
- **Containers and sandboxes** with their own `/tmp` do not see each other's locks, and nothing can notice that. Share `/tmp/aiperf-locks` between them, or set `AIPERF_LOCK_DIR` to a shared folder. Otherwise run one mission at a time.
- **Other programs** are not held back. perfctl notes how many CPUs they kept busy, and warns above one CPU or a tenth of the machine, whichever is more. It does not see their load on a GPU, a disk or the network.
- **`perfctl guard`** takes no lock, and a job whose perfctl was killed with SIGKILL can go on without one.

What was tested: a killed process at every write of a verdict, a record cut in half, and records that disagree. A real power failure was not.
