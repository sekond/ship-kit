---
name: verify
description: Prove that a change in this repository works. The checks to run, how to start the application, how to look at it on the build machine, what to check after a release, and how to report what was not checked. Use before a pull request is marked ready.
---
<!-- ship-kit starter: fill in parts 2 to 4 for this repository, then delete this line. Parts 1 and 5 work as they stand. -->

# Verify a change in @@PROJECT@@

For a pull request, follow parts 1 to 3 in order and report as part 5 says. Part 4 is for the time after
a release and no part of a pull request's verification. A part that says "Nothing" is done.

## 1. The checks a command can run

Run this once and get a clean result:

```
@@VERIFY_COMMAND@@
```

A line that begins with `/` is a command or skill of this repository: invoke it as such. Anything else
is a shell command, run from the repository's root. It is the `verify_command` of `.ship-kit.yml` as it
was when this file was written; where the two differ, the one in `.ship-kit.yml` counts. A red result
ends the verification: report the failing output.

## 2. Start the application

<!-- How to start it on the build machine: the command, how to give it another port (a reviewer starts it
     on a free one), where it keeps its data and how to point that at a throwaway folder, how to see that
     it is up, and how to stop it again by the process id you started. For a library, a command line
     tool or a static site that needs no server, write "Nothing to start." -->

## 3. Look at it

<!-- For a user interface: the exact command that takes a screenshot on this machine (a headless browser
     with the flags that work here), which pages or states to capture for a change, and what to compare
     them with (DESIGN.md, the issue's picture, the same page before the change).
     Without a user interface, write "Nothing to look at." -->

## 4. After a release

Skip this part for a pull request: its change is not released yet.

<!-- How to see that a released version is live: the address and what it must show, or the command to
     run. Write "Nothing: this repository does not deploy." where that holds. -->

## 5. Say what was not checked

List in the pull request, under `## Verification`, one line for each thing you could not check and why:
`Not checked: <what>, because <why>`. Write `Not checked: nothing` when parts 1 to 3 ran. While
the starter's line still stands at the top of this file, one line covers the parts that are comments:
`Not checked: beyond the command, because the verify skill is not filled in`.

When you had to find out how to start the application or look at it here, and this file does not say
it, add what worked to the part it belongs to, in the same pull request. Once parts 2 to 4 are all
filled in, delete the starter's line at the top.
