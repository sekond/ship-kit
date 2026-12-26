---
name: verify
description: Prove that a change in this repository works. The checks to run, how to start the application, how to look at it on the build machine, what to check after a release, and how to report what was not checked. Use before a pull request is marked ready.
---
<!-- ship-kit starter: fill in parts 2 to 4 for this repository, then delete this line. Part 1 and part 5 work as they stand. -->

# Verify a change in @@PROJECT@@

Follow the parts in order. A part that says "Nothing" is done. At the end, report what you ran with its
result and what you could not check (part 5).

## 1. The checks a command can run

Run this once, from the repository's root, and get a clean result:

```bash
@@VERIFY_COMMAND@@
```

It is the `verify_command` of `.ship-kit.yml` as it was when this file was written; where the two differ,
the one in `.ship-kit.yml` counts. A red result ends the verification: report the failing output.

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

<!-- How to see that a released version is live: the address and what it must show, or the command to
     run. Write "Nothing: this repository does not deploy." where that holds. -->

## 5. Say what was not checked

List in the pull request, under `## Verification`, one line for each thing you could not check and why:
`Not checked: <what>, because <why>`. Write `Not checked: nothing` when every part above ran. While
the starter's line still stands at the top of this file, one line covers the parts that are comments:
`Not checked: beyond the command, because the verify skill is not filled in`.

When you had to find out how to start the application or look at it here, and this file does not say
it, add what worked to the part it belongs to, in the same pull request.
