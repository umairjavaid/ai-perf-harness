"""The platform adapter interface: the hands and eyes of a mission on one kind of hardware.

The method loop (contracts, verdicts, stop rules) only compares numbers, so it is the same everywhere. What differs
per platform is how the machine is studied, watched, run on and profiled, and what is risky to touch. An adapter
provides those five things:

  inventory()          what the devices are (stored in .perf/inventory/hardware.json)
  telemetry()          a live per-device sample the resource guard reads while a job runs
  run(cmd, budget)     where and how a recipe's command runs (today: this machine, inside the guard)
  profilers            which profiler tools apply, and parsers for their recorded output
  guard_limits()       device memory a job may use; risky_commands adds live-gate patterns

Every adapter takes a `runner` (runner(argv, timeout=None) -> stdout text, or None when the command is missing or
fails), so the
conformance suite in tests/test_platforms.py can drive each one from recorded output with no hardware.

`status` is "implemented" or "partial", never "validated": what has been shown on real hardware is only what a row
in docs/VALIDATION.md shows, which `evidence` names. An adapter with no such row says "not yet validated".
"""
from __future__ import annotations

from .. import hwprobe


class Platform:
    name = "base"
    summary = ""
    status = "implemented"
    evidence = None             # the docs/VALIDATION.md row this platform has been shown by, or None
    remote = False              # True when commands run on another machine than the harness
    roster_facts: tuple = ()    # facts this platform adds to `perfctl roster --applicable` when it has devices
    profilers: tuple = ()       # profiler tools that apply here (names as in `perfctl profile --tool`)
    recipe_kinds: tuple = ()    # recipe kinds that run here
    risky_commands: tuple = ()  # (regex, kind, why): live-gate patterns this platform adds (see livecheck.py)

    def __init__(self, runner=None, **_):
        self._runner = runner

    # ------------------------------------------------------------------ helpers
    def sh(self, argv, timeout=10):
        """Run a read-only probe command through the injected runner (hwprobe._run by default)."""
        if self._runner is not None:
            return self._runner(list(argv), timeout=timeout)
        return hwprobe._run(list(argv), timeout=timeout)

    @property
    def runner(self):
        return self._runner

    # ------------------------------------------------------------------ the interface
    @classmethod
    def detect(cls, inv: dict) -> bool:
        """True when this platform fits the inventory. Detection reads the inventory, never a stored name."""
        return False

    def inventory(self) -> dict:
        """{"usable": bool, "devices": [{"index": int, "name": str, "memory_total_mib": float|None}], ...}"""
        return {"usable": False, "devices": []}

    def devices(self, inv: dict) -> list:
        """Devices from an inventory already written, without probing again."""
        return []

    def memory(self) -> list:
        """Live device memory: [{"index": int, "total_mib": float, "used_mib": float}]."""
        return []

    def telemetry(self) -> list:
        """Live sample: memory() rows plus util_pct, temp_c, power_w (None when the device does not report them)."""
        return []

    def compute_pids(self) -> set:
        """Process ids using a device now, so the guard can tell a job really ran on it."""
        return set()

    def run(self, cmd: list, budget: dict, **kw) -> dict:
        """Run a recipe command. Local platforms run it on this machine inside the resource guard."""
        from .. import guard
        return guard.run(cmd, budget, **kw)

    def guard_limits(self, inv: dict, device_index: int = 0, live: list | None = None) -> dict | None:
        """Device memory a guarded job may use right now, or None when it cannot be known."""
        return None

    def parsers(self) -> dict:
        """{output kind: function(text) -> parsed}, for recorded profiler and telemetry output."""
        return {}

    def describe(self, inv: dict | None = None) -> dict:
        devs = self.devices(inv or {}) if inv is not None else []
        return {"name": self.name, "summary": self.summary, "status": self.status,
                "evidence": self.evidence or "not yet validated on real hardware",
                "remote": self.remote, "profilers": list(self.profilers), "recipe_kinds": list(self.recipe_kinds),
                "roster_facts": list(self.roster_facts), "devices": len(devs)}
