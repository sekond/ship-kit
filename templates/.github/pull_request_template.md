Closes #

<!-- Every change is tracked by an issue: put its number above, on an issue-N branch. No
     issue yet? Run /triage to file one first — it takes a moment and it is what makes this
     work findable in a year. A release PR is exempt. Anything else genuinely untracked
     needs the `no-issue` label, and CI fails until one of those is true. -->

## What changed

<!-- One paragraph. What a reviewer needs to know before reading the diff. -->

## Changelog line

<!-- One user-facing sentence, in the repo's release-notes voice. It is copied verbatim into
     CHANGELOG.md [Unreleased] at release time. Write `none` and add the `no-changelog`
     label for work with no user-visible effect. -->

## Verification

<!-- For every behavior change, including features and fixes, record the test before
     implementation and its result afterward. Replace both placeholders. Only for a
     non-behavior change, replace the two lines with "Not applicable: <specific reason>"
     and list the checks you ran. Never include secrets.
     Not checked: one line for each thing nobody could check (a screen, a device, the live
     system) and why, or `nothing`. -->

Red: <command> failed <observed failure before implementation>
Green: <command> passed <observed result after implementation>
Not checked: <what could not be checked and why, or `nothing`>

## Deploy impact

<!-- Anything the release needs to know: new secret, new env var, migration, config change,
     a doc that must be updated. Write `none` if none. -->
