minor
### Added
- `build.code_review: off | flagged`, default `off`. This is a trial for one milestone (#300). With `flagged`, the advisor at the spec gate names the issues whose code takes untrusted input, handles money, auth or personal data, deletes or migrates stored data, or runs concurrently. `/build` adds `Deep review: <reason>` to those issues.
- For those issues the reviewer also runs `/code-review high` on the branch's changes. It checks each important lead against the code and the issue's scope, and counts only confirmed ones as findings. The review reports `code-review: <n> leads, <m> confirmed`.
