patch
- `/build` switches the main checkout back to the integration branch after it merges the PRD PR; a checkout
  left on `chore/prd-<name>` made `bin/kit-update` skip the repository, which is how gutes-brot missed three
  releases (#286).
- The preflight refuses an empty issue list (GitHub's listing can lag right after the issues are filed) instead of
  printing `preflight: ok`.
- `/build` writes the PRD itself and lists the checks, never in a table: `/to-spec` cannot be invoked by a session,
  and a `|` in a command broke the PRD's table.
- `/build` step 1 runs `bin/kit-update` only for a kit-status `next:` line that starts with the command.
