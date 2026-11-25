patch
- The last follow-ups from the reviews (#280): `build_serial.py`'s line cap goes from 1000 to 1050 (it was at
  998), stated as a reminder to keep the loop small; the block comment's log is named "the last worker or
  reviewer session's log"; the preflight leaves `Build: …` tracking issues out, as the loop does.
- `/build`: the Limits line and "What the loop does not do" say the advisor answers only when it is on; step 1
  names the `next: bin/kit-update would skip` line as one that is not run; step 6 says a rerun after `go` has no
  PRD branch; step 8 says the chat report is the notification again. `bin/kit-update`'s docstring says
  "untracked".
