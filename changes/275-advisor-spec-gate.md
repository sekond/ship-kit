minor
- `/build` step 4 starts with an advisor (#275): once the issues are filed, one fresh agent on `build.advisor_model`
  (new key, default `claude-fable-5-2`; empty turns it off) that did not write the plan reads the PRD, the issues,
  the standing rules and the code. It returns its points, `owner:` lines for what only the owner can decide,
  `VERDICT: SOUND` or `REVISE`, and `COUNCIL: yes` or `no` with a reason. One round. `/build` fixes or rejects each
  point in `docs/prd/<name>.advisor.md`, and the gate gets an `Advisor` line.
- The LLM council is now called when the advisor says yes (money, auth or security, a migration or deletion of
  stored data, a new external source, more than eight issues) or the owner says `council`, never when the owner
  says no council. A `curl` that is denied counts as `not reached`.
