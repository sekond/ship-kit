# Credentials in serial builds

Run the loop with a dedicated build account. Configure Git, GitHub CLI and Claude
for that account before launch. The loop does not forward the operator's GitHub
token, API keys, SSH agent socket, shell startup settings or other ambient
variables by default. Check account access before moving a build that depended
on inherited authentication.

## Grant one issue an input

1. Put a short-lived, narrowly scoped test credential in the build account's
   main checkout `.env`. Keep that file out of Git and restrict its permissions.
   The loop also accepts a nonempty value in its own environment, which wins.
2. Declare the **name only** in the issue, for example `Needs: env:TEST_API_TOKEN`.
   Check these names when approving the plan. Changing them requires fresh approval.
3. Use a fixture or a credential-free check for reviewer verification. When a
   test genuinely needs the credential, use a configured check or protected CI.
   A missing input blocks the issue before any worker starts.

All children receive only available runtime settings from `HOME`, `PATH`,
`LANG`, `LC_ALL`, `LC_CTYPE`, `TMPDIR` and `CLAUDE_CODE_TMPDIR`, with
`GIT_TERMINAL_PROMPT=0`. These names and `NOTIFY_CMD` are reserved.

| Child of the loop | Additional issue inputs |
| --- | --- |
| Worker, including retries | Names approved for this issue |
| `generated_check` and `verify_affected` | Same as the worker |
| Reviewer, advisor, Git, GitHub CLI and notice hook | None |

Worker tools and check subprocesses can inherit their caller's inputs. The
loop clears the grant after the issue. A later issue needs its own declaration.
Treat the worker and any repository code it runs as trusted with the inputs.

## What remains visible

The loop masks granted values of any length, main `.env` values of six or more
characters and common token or password variables of six or more characters.
It masks literal and JSON-escaped occurrences in its own logs, comments, alerts
and retry diagnostics. The notice hook receives masked text and a link on stdin.
Its log retains a masked tail of up to 4,096 characters. The check command log
keeps up to 65,536 characters. Session and command logs appear after the
process ends. A private temporary file holds raw output
during capture. Interruptions can leave no log for the interrupted step.

Masking cannot reliably catch transformed, partial, URL-encoded or base64
values. It does not filter what an agent writes directly to GitHub, Git,
tool transcripts or other files. Never put secrets in issues, commands or
prompts. Rotate a credential if it might have been disclosed.

Environment filtering does not isolate processes sharing an account. They may
read the same checkout, `.env`, account login files, temporary files or process
information. A worktree shares the account's filesystem permissions. Keep
unrelated credentials outside its reach and use separately isolated execution
for untrusted code or mutually untrusted reviewers.
