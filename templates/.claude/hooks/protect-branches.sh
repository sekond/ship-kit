#!/usr/bin/env bash
# PreToolUse hook: refuse a commit or push that would put commits on a protected branch,
# and refuse any force push. The rule is in CLAUDE.md; this makes it enforced rather than
# remembered, because "never touch main directly" is exactly the rule a long session
# forgets at 2am — commit included, not only push. A session that believes it is on a
# feature branch and is actually on main must be stopped at the first commit, not
# discovered when the push is refused.
#
# Reads the tool call as JSON on stdin. Exit 2 blocks the call and shows stderr to Claude.
set -uo pipefail

PROTECTED='@@PROTECTED@@'
INPUT="$(cat)"

# `python3` on some Windows setups is a Microsoft Store shim that exits non-zero and prints
# nothing useful when no real interpreter is registered under that name — silently emptying
# COMMAND and disabling every check below without any error surfacing. Try python3 first
# (the correct name everywhere else), fall back to python, and treat neither resolving as
# fail-open: a hook that cannot parse its input must not block unrelated Bash calls.
#
# Fail open, but not in silence. From the outside an inert guard is indistinguishable from a
# working one, and sekond's copy ran inert for months on exactly this stub: a direct push to
# main and a force push both sailed through, and there was nothing to notice. The line on
# stderr is what makes that visible the first time instead of never.
COMMAND=""
PARSED=""
for PY in python3 python; do
  if COMMAND="$(printf '%s' "$INPUT" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("command",""))' 2>/dev/null)"; then
    PARSED=1
    break
  fi
done

if [ -z "$PARSED" ]; then
  echo "protect-branches: could not parse the tool payload (no usable python?) — branch checks skipped." >&2
  exit 0
fi

# `git`, then its global options, then the subcommand. Matching the literal "git push" or
# "git commit" is not enough: `git -C /elsewhere commit` contains neither substring, so the
# check was skipped outright and the commit went through unjudged. `-C` and `-c` take a
# value, which is what the optional second token inside the group allows for.
GIT_GLOBALS='([[:space:]]+-[^[:space:]]+([[:space:]]+[^-[:space:]][^[:space:]]*)?)*'
# `git`, or a variable that may hold it (`G=git; $G push`). A variable is judged as if it were git:
# the worst a false match costs is a refused command, and only when it pushes a protected branch.
GIT_VAR='([$][A-Za-z_][A-Za-z0-9_]*|[$][{][A-Za-z_][A-Za-z0-9_]*[}])'
GIT_WORD="(git|$GIT_VAR)"
# A variable counts only in command position: `echo $PATH push` is not a push.
IS_PUSH="((^|[[:space:](])git|(^|[;&|(])[[:space:]]*$GIT_VAR)${GIT_GLOBALS}[[:space:]]+push([[:space:]]|$)"
IS_COMMIT="(^|[[:space:](])git${GIT_GLOBALS}[[:space:]]+commit([[:space:]]|$)"
IS_UPDATE_REF="(^|[[:space:](])${GIT_WORD}${GIT_GLOBALS}[[:space:]]+update-ref${GIT_GLOBALS}[[:space:]]+(refs/heads/)?($PROTECTED)([[:space:]]|$)"

# A command handed to a shell as a string is still that command: look inside it.
if printf '%s' "$COMMAND" | grep -Eq '(^|[[:space:](/])(ba|da|z)?sh([[:space:]]+-[a-z]+)*[[:space:]]+-[a-z]*c[[:space:]]'; then
  COMMAND="$(printf '%s' "$COMMAND" | tr -d "\"'")"
fi

if printf '%s' "$COMMAND" | grep -Eq "$IS_UPDATE_REF"; then
  echo "Blocked: moving a protected branch ($PROTECTED) with git update-ref." >&2
  exit 2
fi

printf '%s' "$COMMAND" | grep -Eq "$IS_PUSH|$IS_COMMIT" || exit 0

if printf '%s' "$COMMAND" | grep -Eq "$IS_PUSH"; then
  # Judge the push invocation, not the whole line. Both checks below used to run against
  # $COMMAND, so in a compound command a word belonging to a DIFFERENT program was read as
  # part of the push: a `gh workflow run ... -f slugs=x` three commands later looked like a
  # force flag, and `gh pr create --base main` looked like a protected target, because the
  # token walk in the second pattern is unanchored and kept consuming across the `&&`.
  # Both of those refused safe work, and each cost a round-trip.
  #
  # So split on the shell's command separators and test only the segments that actually
  # invoke the push. awk rather than sed: a newline in a sed replacement is a GNU
  # extension, and this hook runs on whatever machine the session is on.
  #
  # A separator inside a quoted string (a commit message containing `&&`) splits too. That
  # can only ever produce a spurious block, never a missed one — the safe direction for a
  # guard, and the same direction the old bug failed in.
  PUSH_SEGMENTS="$(printf '%s' "$COMMAND" | awk '{gsub(/&&|\|\||;|&|\||\(|\)/, "\n"); print}')"

  # A here-string, not a pipe: `printf | while` runs the loop body in a subshell in bash,
  # where `exit 2` would leave the subshell and let the command through.
  while IFS= read -r SEGMENT; do
    printf '%s' "$SEGMENT" | grep -Eq "$IS_PUSH" || continue

    # A leading + on a refspec is a force push too.
    if printf '%s' "$SEGMENT" | grep -Eq -- '--force(-with-lease)?\b|(^|[[:space:]])-f([[:space:]]|$)|[[:space:]][+][^[:space:]]'; then
      echo "Blocked: force push. History on a shared branch is not yours to rewrite." >&2
      exit 2
    fi

    # Matches `git push origin main`, `git push -u origin HEAD:main`, and `git push origin main:main`.
    if printf '%s' "$SEGMENT" | grep -Eq "${GIT_WORD}${GIT_GLOBALS}[[:space:]]+push([[:space:]]+[^[:space:]]+)*[[:space:]]+(refs/heads/)?($PROTECTED)([[:space:]]|$)|:(refs/heads/)?($PROTECTED)([[:space:]]|$)"; then
      echo "Blocked: direct push to a protected branch ($PROTECTED)." >&2
      echo "Work on an issue-N branch and open a PR — see CLAUDE.md, Shipping." >&2
      exit 2
    fi
  done <<< "$PUSH_SEGMENTS"
fi

if printf '%s' "$COMMAND" | grep -Eq "$IS_COMMIT"; then
  # Judge the repository the commit actually targets, not whichever one the session happens
  # to be sitting in. This check used to read HEAD from the hook's own cwd, so both
  # `git -C /elsewhere commit` and `cd /elsewhere && git commit` were judged against the
  # session's repo. A session on a feature branch — the ordinary state of a worktree under
  # .claude/worktrees/ — could therefore commit straight onto a sibling checkout's main and
  # the guard would agree. That is luck, not enforcement.
  #
  # awk splits the command the way the push half does, then walks each segment's tokens: a
  # bare `cd <path>` segment sets the directory for the segments after it, and a `-C <path>`
  # among git's GLOBAL options overrides it for that one invocation. Position matters —
  # after the subcommand, `git commit -C <commit>` means "reuse that message" and is none of
  # our business. One line out per `git commit` found: the directory to judge, `.` for the
  # session's own cwd.
  COMMIT_DIRS="$(printf '%s' "$COMMAND" | awk '
    BEGIN { SQ = sprintf("%c", 39); DQ = sprintf("%c", 34) }
    # Quote-aware, so a path with a space in it stays one token.
    function tokenize(s,   i, c, tok, q, n) {
      split("", T); n = 0; tok = ""; q = ""
      for (i = 1; i <= length(s); i++) {
        c = substr(s, i, 1)
        if (q != "") { if (c == q) q = ""; else tok = tok c }
        else if (c == DQ || c == SQ) q = c
        else if (c == " " || c == "\t") { if (tok != "") { T[++n] = tok; tok = "" } }
        else tok = tok c
      }
      if (tok != "") T[++n] = tok
      return n
    }
    # The `)` outside quotes that close a scope: each `$(` takes one of them first.
    function closers(s,   i, c, q, opens, shut) {
      q = ""; opens = 0; shut = 0
      for (i = 1; i <= length(s); i++) {
        c = substr(s, i, 1)
        if (q != "") { if (c == q) q = ""; continue }
        if (c == DQ || c == SQ) q = c
        else if (c == "$" && substr(s, i + 1, 1) == "(") { opens++; i++ }
        else if (c == ")") { if (opens > 0) opens--; else shut++ }
      }
      return shut
    }
    # A subshell `( … )` is a scope: a `cd` inside it does not carry over to what follows, so
    # the directory is saved on `(` and restored on `)`. `$( … )` opens no scope here (its
    # `cd` is part of an assignment, not a command), and its closing `)` restores nothing.
    {
      gsub(/&&|\|\||;|&|\|/, "\n")
      nseg = split($0, SEG, "\n")
      cd_dir = "."; depth = 0
      for (s = 1; s <= nseg; s++) {
        seg = SEG[s]
        sub(/^[ \t]+/, "", seg)
        while (substr(seg, 1, 1) == "(") { STACK[++depth] = cd_dir; seg = substr(seg, 2); sub(/^[ \t]+/, "", seg) }
        closes = closers(seg)
        sub(/\)[ \t]*$/, "", seg)
        n = tokenize(seg)
        if (n > 0 && T[1] == "cd") {
          if (n >= 2) cd_dir = T[2]
        } else if (n > 0 && T[1] == "git") {
          dir = cd_dir; explicit = 0
          for (j = 2; j <= n; j++) {
            if (T[j] == "-C" && j < n) { dir = T[++j]; explicit = 1; continue }
            if (substr(T[j], 1, 2) == "-C" && length(T[j]) > 2) { dir = substr(T[j], 3); explicit = 1; continue }
            if (T[j] == "-c" && j < n) { j++; continue }
            if (substr(T[j], 1, 1) == "-") continue
            if (T[j] == "commit") {
              print dir
              # Inside a subshell, judge every directory still in play: a scope this parser
              # closed too early or too late then errs toward refusing.
              if (!explicit) for (d = 1; d <= depth; d++) print STACK[d]
            }
            break
          }
        }
        for (k = 0; k < closes; k++) if (depth > 0) cd_dir = STACK[depth--]
      }
    }
  ')"

  # A commit matched the pattern but awk recognised no invocation — an env assignment in
  # front of it, say. Judging the session's cwd is the answer this hook has always given,
  # and the safe direction to guess in.
  [ -n "$COMMIT_DIRS" ] || COMMIT_DIRS="."

  while IFS= read -r DIR; do
    [ -n "$DIR" ] || continue
    CURRENT_BRANCH="$(git -C "$DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    if printf '%s' "$CURRENT_BRANCH" | grep -Eq "^($PROTECTED)$"; then
      WHERE=""
      [ "$DIR" = "." ] || WHERE=" (in $DIR)"
      echo "Blocked: commit on a protected branch ($PROTECTED)." >&2
      echo "HEAD is on ${CURRENT_BRANCH}${WHERE}. Create the issue, branch off it, then commit" >&2
      echo "— see CLAUDE.md, Shipping. If this is a worktree, confirm it actually resolved to" >&2
      echo "its own branch and not the main checkout before retrying." >&2
      exit 2
    fi
  done <<< "$COMMIT_DIRS"
fi

exit 0
