patch
- **A product repository's detect-secrets hook passes on what the kit renders (#424).** Two rendered lines
  failed it in a sync pull request: the checksum of `scripts/check_commit.py` in `issue-link.yml` and the
  name of a secret in `scripts/release_candidate.py`. Both carry `# pragma: allowlist secret` now, the
  first on the `run:` line of its step, where detect-secrets looks for it. The kit's own tests run
  detect-secrets 1.5.0 on the rendered tree.
