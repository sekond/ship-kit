minor
- `/build` asks the LLM council about the spec again, only when the owner asks for it (#272). Step 4 sends the PRD
  and the issues to the council's HTTP API (`LLM_COUNCIL_URL`, default this machine's Tailscale address on port
  3020) in the background, with a 45-minute limit. The orchestrator answers each point in
  `docs/prd/<name>.council.md`, and the gate gets a `Council` line. It never holds up `go` and has no part in the
  loop or in merges. 1.59.0 had removed the step along with `scripts/council.py`; no script or `build.council`
  key comes back.
