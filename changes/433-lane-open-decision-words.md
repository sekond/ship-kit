patch
- **An error case in the acceptance criteria no longer makes a small issue planned (#433).** The lane of
  `/build` took an issue for one that leaves a decision open when its text said "unknown", "sensitive" or
  "high risk", so "An unknown family prints an error" asked for a plan. The lane now reads only the words for a
  decision nobody took: undecided, tbd, to be decided, open question, unclear, ambiguous, uncertain. `/issue`
  screens, routes and merges by the same words as before.
