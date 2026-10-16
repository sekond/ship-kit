---
description: Turn a raw thought into a properly labelled GitHub issue, after you approve the draft
argument-hint: "[the thought, in your own words]"
allowed-tools:
  - Bash
  - Read
  - Grep
  - Glob
---

# Triage: $ARGUMENTS

Turn that into a filed issue in @@REPO@@. You draft; the user approves; then you create.
Never create an issue before the approval word.

## 1. Check it is not already filed

`gh issue list --state all --limit 60 --search "<key terms>"`. If something close exists:
say so, quote its number and title, and ask whether to comment on it instead. A duplicate
issue costs more than the second it takes to search.

## 2. Classify

- **Type** — `bug` if behaviour differs from what it should be, `feature` if a capability is
  missing, `chore` for maintenance and dependencies, `docs` for documentation only,
  `security` if it has any security dimension at all. When it sits between bug and feature,
  ask which one it is rather than guessing: the label drives the version bump.
- **Priority** — `P0` production is broken for everyone, `P1` important and time-sensitive,
  `P2` normal, `P3` cosmetic. Say why you chose it in one clause.
- **Area** — one of: `pipeline`, `site`, `seo`, `data`, `repo`
- **`breaking`** — only if a user-visible contract changes. It forces a major version.

## 3. Draft the body

Use the matching issue form's fields, in its order. Fill every required field. Two rules:

- **Done when** must be checkable by someone who did not write it. "Works properly" is not
  a success criterion. For a bug, the first box is always the failing-first test.
- Write what you actually know. Do not invent reproduction steps the user did not give —
  write "reported by the owner; steps not captured" and leave it honest.

Investigate before drafting when the repo can answer a question the issue leaves open:
read the code path, name the file and line you believe is responsible. An issue that names
the suspect file saves the next session a search.

## 4. Show and wait

Print the exact title, labels and body. Then stop and ask. On "ok" / "go" / "yes":

```
gh issue create --title "<title>" --body-file <tmp> --label "<type>,<priority>,<area>"
```

Report the issue URL. If the user corrects anything, redraft and ask again — do not create
a half-right issue and edit it afterwards.

## 5. Set the flow label

- Clear scope and small → `ready`.
- Needs a plan before code → `needs-plan`. Say which question the plan has to answer.
