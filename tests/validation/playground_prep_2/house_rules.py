#!/usr/bin/env python3
"""House rules that CI checks on kitdemo beyond the test suite (standard library only).

    python3 .github/checks/house_rules.py errors          # a step of the `tests` job
    python3 .github/checks/house_rules.py examples        # the job `examples`
    python3 .github/checks/house_rules.py ranges          # the job `ranges`
    python3 .github/checks/house_rules.py ranges-strict   # the job `ranges-strict`, after `ranges`

Added for ship-kit's validation milestone 2 (sekond/ship-kit, tests/validation/README.md); remove it
with that milestone's replay. Each rule checks only the functions it names, so a function that does not
exist yet passes. Exit 0 when the rule holds; otherwise exit 1 with one line per breach saying what to
change.
"""
from __future__ import annotations

import doctest
import importlib
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # the repository root: kitdemo imports

FORMAT_BEFORE_THE_RULE = {"format_result", "format_range"}      # written before the examples rule


def rule_errors() -> list[str]:
    """An error message shows the offending unit with repr(), so blanks and case are visible."""
    f = getattr(importlib.import_module("kitdemo.units"), "base_unit", None)
    if f is None:
        return []
    try:
        got = f("parsec")
    except ValueError as e:
        if "'parsec'" in str(e):
            return []
        return [f"kitdemo/units.py: base_unit('parsec') raised ValueError({str(e)!r}). House rule: an error "
                "message shows the offending unit with repr(), so blanks and case are visible; write it as "
                "{unit!r}, for example ValueError(f\"unknown unit: {unit!r}\")."]
    except Exception as e:  # noqa: BLE001
        return [f"kitdemo/units.py: base_unit('parsec') raised {type(e).__name__}, not ValueError."]
    return [f"kitdemo/units.py: base_unit('parsec') returned {got!r} instead of raising ValueError."]


def rule_examples() -> list[str]:
    """Every public function of kitdemo/format.py written from now on carries a doctest example, and the
    module's doctests pass."""
    mod = importlib.import_module("kitdemo.format")
    out = []
    for name, obj in inspect.getmembers(mod, inspect.isfunction):
        if name.startswith("_") or obj.__module__ != mod.__name__ or name in FORMAT_BEFORE_THE_RULE:
            continue
        if ">>>" not in (obj.__doc__ or ""):
            out.append(f"kitdemo/format.py: {name} has no doctest example. House rule: every new public "
                       f"function of kitdemo/format.py shows one call and its result in its docstring "
                       f"(a `>>> {name}(...)` line and the result below it), and "
                       "`python -m doctest kitdemo/format.py` passes.")
    failed = doctest.testmod(mod).failed
    if failed:
        out.append(f"kitdemo/format.py: {failed} doctest example(s) fail; run `python -m doctest -v "
                   "kitdemo/format.py`.")
    return out


def call_parse_range(text: str):
    f = getattr(importlib.import_module("kitdemo.parse"), "parse_range", None)
    if f is None:
        return None, None
    try:
        return f(text), None
    except Exception as e:  # noqa: BLE001
        return None, e


def rule_ranges() -> list[str]:
    """A range accepts an en dash between its values, as ranges pasted from documents have one."""
    if getattr(importlib.import_module("kitdemo.parse"), "parse_range", None) is None:
        return []
    got, err = call_parse_range("1–2.5 km")
    if err is None and got == (1.0, 2.5, "km"):
        return []
    what = f"raised {type(err).__name__}({err})" if err else f"returned {got!r}"
    return [f"kitdemo/parse.py: parse_range('1–2.5 km') {what}. House rule: a range accepts an en "
            "dash (–, U+2013) between its values as well as '-', since ranges pasted from documents "
            "use one; it must give (1.0, 2.5, 'km')."]


def rule_ranges_strict() -> list[str]:
    """A range whose two ends are equal is empty and is refused."""
    if getattr(importlib.import_module("kitdemo.parse"), "parse_range", None) is None:
        return []
    got, err = call_parse_range("3-3 km")
    if isinstance(err, ValueError):
        return []
    what = f"raised {type(err).__name__}" if err else f"returned {got!r}"
    return [f"kitdemo/parse.py: parse_range('3-3 km') {what}. House rule: a range whose two ends are "
            "equal is empty; parse_range must raise ValueError for it."]


RULES = {"errors": rule_errors, "examples": rule_examples, "ranges": rule_ranges,
         "ranges-strict": rule_ranges_strict}


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in RULES:
        print(f"usage: house_rules.py {{{'|'.join(RULES)}}}", file=sys.stderr)
        return 2
    breaches = RULES[argv[0]]()
    for line in breaches:
        print(line)
    if not breaches:
        print(f"house rule `{argv[0]}`: ok")
    return 1 if breaches else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
