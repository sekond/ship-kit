---
description: Show a finished milestone to the owner in five minutes — start the app, walk its Done-when outcomes in a browser, post one screenshot per outcome on the tracking issue. Run by the build dispatcher when a milestone completes; not for humans
argument-hint: "<milestone title>"
allowed-tools:
  - Bash
  - Read
  - Write
  - Glob
  - Skill
---

# Demo of milestone $ARGUMENTS

The milestone is merged. The owner has not tried it, and will look at your comment on a
phone. Your job: make what was built visible, honestly, in a few screenshots, and say in a
few lines how it looks. You do not change code or open issues.

## 1. What to show

```bash
gh api "repos/@@REPO@@/milestones?state=all&per_page=100" -q ".[] | select(.title==\"$ARGUMENTS\") | .description"
gh issue list --milestone "$ARGUMENTS" --state closed --limit 50 --json number,title,body
```

Take the milestone's **Done when** outcomes (its description) and, where they are vague, the
closed issues' Done-when boxes that a user can see. Pick at most eight outcomes a screen can
show. Skip what has no screen (a migration, a test); name those at the end.

## 2. Run it

You are in a fresh worktree of `@@INTEGRATION_BRANCH@@`. Start the app the way the owner would:
`@@BUILD_TRY_IT@@` — the part before `→` is the command, the part after is where to look.
Never on the owner's data. Before you start the app, give it throwaway data: point
`XDG_DATA_HOME`, `XDG_CONFIG_HOME` and `XDG_STATE_HOME` at folders under one
`mktemp -d` in the app's environment only, and set the repository's own data setting there too (the `Data:` line of
`CLAUDE.md` or the README names it, e.g. `TODO_DB=$TMP/todo.db`). Keep `HOME` and the cache folder (the
browser and the package caches live there), and keep the tools' own homes: set
`UV_PYTHON_INSTALL_DIR="$(uv python dir)"` and `UV_TOOL_DIR="$(uv tool dir)"` before you
redirect `XDG_DATA_HOME`, so `uv run` still finds the Pythons it installed there. Use only the app's seed data or a few obviously sample items.
If you cannot tell where the app keeps its data, or cannot point it elsewhere, do not start it, and post
that instead of screenshots.

Run it in the background, wait until the address answers, and stop it at the end. If it
does not start within two minutes, post that instead of screenshots: the command and the last
20 lines of its output, with every value that looks like a key, token, password or connection
string replaced by `[redacted]`.

Write a small Playwright script (Python, `uv run --with playwright` and `playwright install
chromium` if the browser is missing) that, per outcome: opens the page, does the minimum the
user would do (type, click, press the key the PRD names), and saves a screenshot to
`demo/<n>-<slug>.png`. One desktop screenshot (1280×800) per outcome, plus one at 390 px wide
for the main page. No screenshot shows data that looks real but is not: if the app needs data,
use its own seed or create a few obviously sample items through the UI.

## 3. Publish

Screenshots go on the branch `build-demo` (never `@@INTEGRATION_BRANCH@@`), one folder per
milestone, so the comment can link them. Run this block as a single Bash call: `$SHOTS` and its
cleanup last only that long.

```bash
SLUG=$(echo "$ARGUMENTS" | tr -cs 'A-Za-z0-9' '-' | sed 's/-$//' | tr A-Z a-z)
SHOTS=$(mktemp -d)
trap 'rm -rf "$SHOTS"' EXIT
mv demo/*.png "$SHOTS"/
if git ls-remote --exit-code --heads origin build-demo >/dev/null; then
  git fetch origin build-demo && git switch -C build-demo origin/build-demo
else
  git switch --orphan build-demo && git rm -rfq . 2>/dev/null || true
fi
mkdir -p "demo/$SLUG" && mv "$SHOTS"/*.png "demo/$SLUG/" && git add "demo/$SLUG"
git commit -m "Demo of $ARGUMENTS" && git push origin build-demo
```

If any of these fails, stop and end with `DEMO: failed — <the error>`: a comment that links
images which were never pushed is worse than none. The screenshots are visible to anyone who
can read the repository; never capture a page that shows a key or personal data.

Then write the comment to `demo-comment.md` in the current folder (the dispatcher posts it):

```markdown
### Demo — <milestone>

<one sentence: what a user can do now that they could not before>

**1. <outcome, in the user's words>**
![<outcome>](https://github.com/@@REPO@@/blob/build-demo/demo/<slug>/1-<name>.png?raw=true)

…

**How it looks** (`build.design`: @@BUILD_DESIGN@@; leave this part out when it is `off`)
<at most three lines: `/impeccable critique` on these screenshots against `PRODUCT.md` and `DESIGN.md` —
what works, the one thing that most needs polish. "impeccable not installed" when it is not.>

Not shown on screen: <outcomes without a screen, or "nothing">.
Try it yourself: `@@BUILD_TRY_IT@@`
```

Run the humanizer skill (`humanizer:humanizer`, on the claude.ai account) over the comment's prose before you finish, when
`build.humanize` is `on` (@@BUILD_HUMANIZE@@): the owner reads it first.

End your answer with `DEMO: posted` when the file exists, or `DEMO: failed — <one line why>`.
