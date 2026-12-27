"""A ceiling on what one run of the build loop starts and spends (#441).

`build.run_max_sessions` and `build.run_max_usd`, both empty by default: no ceiling. The loop asks
`Tally.reached()` before every session and tells the tally when one starts and what it reported. A session
counts with the whole `max_budget_usd` from its start; the cost it reports replaces that. So a session that
reports none (Codex gives no figure; a timeout or a cut-off stream ends without one) keeps the session budget,
and no provider runs past the ceiling unseen. With `run_max_sessions` alone the budget is not judged: one that
is no number counts nothing, and the run's totals say so."""
from __future__ import annotations

import math


def figure(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def limits(config) -> tuple:
    """(most sessions or None, most USD or None). ValueError for a value that is no ceiling."""
    most, cost = (None if value in (None, "") else value
                  for value in (config.get("run_max_sessions"), config.get("run_max_usd")))
    if most is not None and (type(most) is not int or most < 1):
        raise ValueError("build.run_max_sessions must be a whole number from 1 (empty: no ceiling)")
    if cost is not None and (not figure(cost) or not cost):
        raise ValueError("build.run_max_usd must be a number above 0 (empty: no ceiling)")
    if cost is not None and (not figure(budget(config)) or not budget(config)):
        raise ValueError("build.max_budget_usd must be a number above 0: with build.run_max_usd a session "
                         "without a cost figure counts with it")
    return most, cost


def budget(config):
    return config.get("max_budget_usd", 25)


def usd(value) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".") if value != int(value) else str(int(value))


def describe(config) -> str:
    """The ceiling in words, for the approval and the start of a run."""
    most, cost = limits(config)
    parts = ([f"{most} session{'s' if most != 1 else ''}"] if most is not None else []) + (
        [f"{usd(cost)} USD (a session without a cost figure counts with {usd(budget(config))} USD)"]
        if cost is not None else [])
    return " and ".join(parts) or "none (build.run_max_sessions and build.run_max_usd are empty)"


def blocked(why, pending: str) -> str:
    """The block comment of the issue a run's ceiling stopped: the line, and what stood open on the issue."""
    waits = f"Open on the issue at that point: {pending}." if pending else "No step of the issue had failed at that point."
    return (f"the run reached its ceiling: {why}\n\n{waits} What it pushed stays. Raise or empty the key in the "
            "build block (and sync) if a run should go further; another start counts from zero.")


class Tally:
    """What one run started and what its sessions cost."""
    def __init__(self, config):
        (self.most, self.cost), self.budget = limits(config), budget(config)
        if not figure(self.budget):               # only possible without run_max_usd: limits() refuses it with one
            self.budget = None
        self.sessions, self.reported, self.open = 0, 0.0, 0   # `open`: started, no figure (yet)

    @property
    def limited(self) -> bool:
        return self.most is not None or self.cost is not None

    def start(self) -> None:
        """A session starts: it counts as one, and with the session budget until it reports a cost."""
        self.sessions += 1
        self.open += 1

    def end(self, cost) -> None:
        """The session started last ended and reported `cost`. Anything but a figure leaves the budget."""
        if figure(cost) and self.open:
            self.reported += cost
            self.open -= 1

    @property
    def spent(self) -> float:
        return self.reported + self.open * (self.budget or 0)

    def unpriced(self) -> str:
        if not self.open:
            return ""
        some = f"; {self.open} session{'s' if self.open != 1 else ''} without a cost figure "
        if self.budget is None:                   # no figure to count them with, and the summary says so
            return some + f"{'is' if self.open == 1 else 'are'} not in the sum (build.max_budget_usd is no number)"
        return some + f"count{'s' if self.open == 1 else ''} with {usd(self.budget)} USD each"

    def reached(self) -> str:
        """Why no further session starts in this run, in one line with the total and the limit, or ""."""
        if self.most is not None and self.sessions >= self.most:
            return f"{self.sessions} of {self.most} sessions started (build.run_max_sessions)"
        if self.cost is not None and self.spent >= self.cost:
            return (f"{usd(round(self.spent, 2))} USD counted, the ceiling is {usd(self.cost)} USD "
                    f"(build.run_max_usd{self.unpriced()})")
        return ""

    def line(self) -> str:
        """The run's totals for its summary."""
        most = f" of {self.most}" if self.most is not None else ""
        cost = f" of {usd(self.cost)}" if self.cost is not None else ""
        return (f"{self.sessions}{most} session{'s' if self.sessions != 1 or most else ''} started, "
                f"{usd(round(self.spent, 2))}{cost} USD counted{self.unpriced()}")
