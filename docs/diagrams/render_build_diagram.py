"""Render the roles diagram of the autonomous build to docs/diagrams/build.svg.

The same drawing language as the build diagram on sekond's practice page: border encodes the
role (solid ink: a Claude session; dashed: the council, other vendors; grey: a script or store;
green: the owner's two words). Colours are literal, not CSS variables, because GitHub shows the
file through an <img>; a paper background keeps it legible in dark mode. Change the diagram
here and rerun it, never by hand in the SVG.
Run: python3 docs/diagrams/render_build_diagram.py
"""
from pathlib import Path

OUT = Path(__file__).resolve().parent / "build.svg"

PAPER, INK_C, MID, MUTED, ACCENT, GREY_C = "#f7f7f7", "#111111", "#555555", "#666666", "#1d7a4f", "#9a9a9a"
SANS = "system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"

INK = f'fill="none" stroke="{INK_C}" stroke-width="1.56"'
DASH = INK + ' stroke-dasharray="3 5"'
GREY = f'fill="none" stroke="{GREY_C}" stroke-width="1.2"'
GREEN = f'fill="{ACCENT}" fill-opacity=".22" stroke="{ACCENT}" stroke-width="2"'
STYLE = {"ink": INK, "dash": DASH, "grey": GREY, "green": GREEN}
TITLE = f'font-family="{SANS}" font-size="15.5" font-weight="500" fill="{INK_C}" text-anchor="middle"'
SUB = f'font-family="{MONO}" font-size="12" fill="{MID}" text-anchor="middle"'
LBL = f'font-family="{MONO}" font-size="12" fill="{MUTED}"'

# (style, title, [sub lines]) — what each role is and does, as of ship-kit 1.43.
BOX = {
    "owner": ("green", "Owner · contract go, ship go", ["unparks, answers questions"]),
    "orch": ("ink", "Orchestrator · Opus", ["/build: /grill-me, /to-spec", "PRD, issues with a contract",
                                             "the contract page the owner confirms"]),
    "council": ("dash", "LLM council", ["models from other vendors", "anonymous ranking, a chairman",
                                         "on a merge: what is merged already"]),
    "disp": ("grey", "Dispatcher · no model", ["scripts/build.py, a user service", "/agree first: an Opus session",
                                                "own checks, waits for CI, merges"]),
    "tm": ("ink", "Task manager · Opus", ["fresh per milestone, with a summary", "answers, retries, splits, parks",
                                           "signals: a Haiku quick look first"]),
    "workers": ("ink", "Workers · Sonnet", ["/issue N --orchestrated", "builds to the agreed checks",
                                             "failing test first, own worktree", "only the files in its contract"]),
    "rev": ("ink", "Reviewer · Opus", ["/review after the PR's checks", "full, or short for a follow-up",
                                        "approve or send back", "one follow-up per PR"]),
    "gh": ("grey", "GitHub", ["issues, PRs, milestones, board", "build-rules.md: standing rules"]),
    "demo": ("ink", "Demo and retro", ["/demo: a screenshot per outcome", "retro: stats, lessons, kit fixes"]),
    "kit": ("grey", "ship-kit · no model", ["bin/kit-update syncs every repo", "dispatchers restart on a new build.py"]),
    "ship": ("green", "/ship", ["release on go"]),
}

ARIA = ("The autonomous build, ship-kit 1.43. The owner confirms the contract page with go, says go on ship, "
        "unparks and answers questions. The orchestrator writes the PRD and issues with contracts and asks the LLM "
        "council at the spec gate. The dispatcher, a user service (the build user's, with autostart), starts on the "
        "confirmed page, sends events to the task manager and gets verdicts back; a Haiku quick look sees signals "
        "first. A short Opus session agrees each issue's checks before the worker starts. Workers build to those "
        "checks within their contract's files and hand ready pull requests to the dispatcher, which runs its own "
        "checks, sends failures and red CI back to the worker, starts the reviewer once the PR's checks are done and "
        "asks the council about a risky merge, telling it what is merged already. The reviewer approves or sends "
        "back, with one follow-up per PR; the dispatcher merges. When a milestone is done, a demo and a retro follow, "
        "then ship releases on the owner's go. ship-kit keeps every repository on the same skills and dispatcher.")


def rect(style, x, y, w, h, rx=3):
    return f'<rect {STYLE[style]} x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}"/>'


def box(key, x, y, w, h):
    style, title, subs = BOX[key]
    cx, n = x + w / 2, len(subs)
    block = 20 + 17 * (n - 1) if n else 0
    ty = y + (h - block) / 2 + 5.5
    out = [rect(style, x, y, w, h), f'<text {TITLE} x="{cx:g}" y="{ty:.1f}">{title}</text>']
    out += [f'<text {SUB} x="{cx:g}" y="{ty + 20 + 17 * i:.1f}">{s}</text>' for i, s in enumerate(subs)]
    return "".join(out)


def path(d, kind):
    if kind == "g":
        return (f'<path fill="none" stroke-linecap="round" stroke-linejoin="round" stroke="{ACCENT}" '
                f'stroke-width="1.9" d="{d}" marker-end="url(#m-g)"/>')
    a = f'fill="none" stroke-linecap="round" stroke-linejoin="round" stroke="{MID}" stroke-width="1.4"'
    if kind == "d":
        a += ' stroke-dasharray="3 5"'
    return f'<path {a} d="{d}" marker-end="url(#m-i)"/>'


def label(text, x, y, anchor="middle"):
    return f'<text {LBL} text-anchor="{anchor}" x="{x:g}" y="{y:g}">{text}</text>'


def defs():
    mk = lambda c, s: (f'<marker id="m-{s}" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8" markerHeight="8" '
                       f'orient="auto" markerUnits="userSpaceOnUse"><path d="M1 1 L7 4 L1 7" fill="none" stroke="{c}" '
                       'stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></marker>')
    return f'<defs>{mk(MID, "i")}{mk(ACCENT, "g")}</defs>'


def render() -> str:
    L, R, LW, RW = 14, 464, 325, 275
    rows = {"A": (10, 66), "B": (121, 108), "C": (276, 108), "D": (431, 125), "E": (603, 90), "F": (740, 90)}
    y = lambda r: rows[r][0]
    b = lambda r: rows[r][0] + rows[r][1]
    mid = lambda r: rows[r][0] + rows[r][1] / 2
    gap = lambda r1, r2: (b(r1) + y(r2)) / 2
    p = [
        path(f"M364 {b('A')} V{gap('A', 'B'):g} H176 V{y('B') - 2}", "g"),               # owner -> orchestrator
        path(f"M496 {y('A') + 27} H777 V{mid('F'):g} H741", "g"),                          # owner -> ship
        path(f"M339 {y('B') + 40} H462", "d"), path(f"M464 {y('B') + 72} H341", "d"),      # spec gate, verdict
        path(f"M176 {b('B')} V{y('C') - 2}", "i"),                                          # orchestrator -> dispatcher
        path(f"M339 {y('C') + 40} H462", "i"), path(f"M464 {y('C') + 72} H341", "i"),      # events, verdicts
        path(f"M300 {y('C')} V{gap('B', 'C'):g} H601 V{b('B') + 2}", "d"),                 # risky merge
        path(f"M150 {b('C')} V{y('D') - 2}", "i"),                                          # dispatcher -> workers
        path(f"M202 {y('D')} V{b('C') + 2}", "i"),                                          # ready PR -> dispatcher
        path(f"M314 {b('C')} V{gap('C', 'D'):g} H601 V{y('D') - 2}", "i"),                 # dispatcher -> reviewer
        path(f"M176 {b('D')} V{y('E') - 2}", "i"),                                          # workers -> GitHub
        path(f"M527 {b('D')} V{gap('D', 'E'):g} H290 V{y('E') - 2}", "i"),                 # reviewer -> GitHub
        path(f"M339 {mid('E') + 10:g} H462", "i"),                                          # milestone done
        path(f"M601 {b('E')} V{y('F') - 2}", "i"),                                          # demo -> ship
    ]
    boxes = [
        box("owner", 232, y("A"), 264, rows["A"][1]),
        box("orch", L, y("B"), LW, rows["B"][1]), box("council", R, y("B"), RW, rows["B"][1]),
        box("disp", L, y("C"), LW, rows["C"][1]), box("tm", R, y("C"), RW, rows["C"][1]),
        box("workers", L, y("D"), LW, rows["D"][1]), box("rev", R, y("D"), RW, rows["D"][1]),
        box("gh", L, y("E"), LW, rows["E"][1]), box("demo", R, y("E"), RW, rows["E"][1]),
        box("kit", L, y("F"), LW, rows["F"][1]), box("ship", R, y("F"), RW, rows["F"][1]),
    ]
    labels = [
        label("spec gate", 401, y("B") + 30), label("verdict", 401, y("B") + 90),
        label("events", 401, y("C") + 30), label("verdicts", 401, y("C") + 90),
        label("risky merge", 450, gap("B", "C") - 6),
        label("spawn; send back", 142, gap("C", "D") + 4, "end"),
        label("ready PR", 210, gap("C", "D") + 4, "start"),
        label("after its checks", 458, gap("C", "D") - 6),
        label("milestone done", 401, mid("E")),
    ]
    ly = b("F") + 30
    legend = [rect("ink", 14, ly, 16, 16, 2), label("Claude session", 38, ly + 12.5, "start"),
              rect("dash", 150, ly, 16, 16, 2), label("council, other vendors (dashed: on request)", 174, ly + 12.5, "start"),
              rect("grey", 500, ly, 16, 16, 2), label("script, store", 524, ly + 12.5, "start"),
              rect("green", 628, ly, 16, 16, 2), label("owner's two words", 652, ly + 12.5, "start")]
    h = ly + 30
    body = "".join(p + boxes + labels + legend)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 {h:g}" width="820" height="{h:g}" '
            f'role="img" aria-label="{ARIA}"><title>The autonomous build</title>'
            f'<rect x="0" y="0" width="820" height="{h:g}" fill="{PAPER}"/>{defs()}{body}</svg>\n')


if __name__ == "__main__":
    OUT.write_text(render())
    print(f"wrote {OUT.relative_to(OUT.parent.parent.parent)}")
