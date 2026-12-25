# Credentials in serial builds

Run trusted builds through the installed owner service. The following grant and
masking rules apply to the existing Claude-only path. Use the existing Git,
GitHub CLI and Claude logins in that home. The loop does not forward the operator's GitHub
token, API keys, SSH agent socket, shell startup settings or other ambient
variables by default. Check account access before moving a build that depended
on inherited authentication.

## Grant one issue an input

1. Put a short-lived, narrowly scoped test credential in the owner's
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

## What a build session can reach

Every provider session, every configured check (`generated_check`, `verify_affected`) and every git
command the loop runs in the build worktree starts inside the build boundary
([build_boundary.py](../templates/scripts/build_boundary.py)): an allow-list of paths that the kernel
enforces with Landlock for the process and all its children. It needs no extra account and no root.
The loop refuses to start (exit 7) on a kernel without Landlock ABI 3.

| | A session |
| --- | --- |
| Reads and writes | the build worktree, git objects and refs, `~/.cache`, `~/.npm`, the temp folders, its own provider's session files |
| Reads only | system folders, installed tools (`~/.local`, `~/.npm-global`), `~/.gitconfig`, the repository's `.git/config` and hooks, Claude Code's `settings.json`, plugins and skills |
| Cannot open | the GitHub login (`~/.config/gh`), `~/.config/claude-build`, the main checkout's files and `.env`, other repositories, shell start-up files, the other provider's login, `~/.claude.json` |

`build.boundary_read` and `build.boundary_write` in `.ship-kit.yml` add paths a project needs.

A session holds no GitHub login. Its `gh` and its `git push` and `git fetch` are
[build_broker.py](../templates/scripts/build_broker.py): the call goes to the loop, which runs it with
the owner's login when it is on the list for the session's role, and refuses it with a reason otherwise.

- Every role reads its repository: issues, pull requests, checks, run logs, `GET` on `repos/<repo>/...`.
- The worker comments on and labels its issue, opens and edits the pull request of `issue-N`, and pushes
  `issue-N`. Never forced, never another branch.
- The reviewer posts its review on its pull request, labels it, sets its milestone, and files or edits
  follow-up issues. It cannot edit an approved issue.
- The advisor comments on the issue.
- Nobody merges, closes, deletes, starts workflows, reads secrets or reaches another repository.

The loop alone uses the login, and only in the main checkout: it pushes the worktree's commit by its ID
with git hooks off, so nothing a session wrote runs with the login.

What remains, on one account: a session reads and can use its own provider's login files, and it can
reach network services the unit does not hide. The system unit's limits still apply around all of it.

## Routed roles on the existing account

The opt-in controller uses `scripts/build_role.py` for one validated v1 request
at a time. This helper alone does not enable routing or change a pinned build.
Both preflight and dispatch recheck the active owner service, its invocation
and the linked `.claude/worktrees/build` checkout at the requested head.
Planning, advice and review get read-only access. Implementation can propose
whole-file replacements or creations. No CLI gets a writable checkout.

Only the controller can derive a grant from the verified approval. Its exact
fields are a separate copy of the v1 `request`, `prompt_sha256` for the final
UTF-8 stdin, `files` mapping relative paths to approved SHA-256 digests, and
`writes`, a list of exact implementation paths. Use a separate grant per attempt
and role. Never derive one from a provider response or untrusted review head.
The controller supplies its own fixed response schema and effort. For tool-free
Claude, include needed approved context and response instructions in the prompt.
Never include credentials or another session's transcript.

The controller verifies the selected regular files against their approved
hashes. Only the run prompt on stdin carries the selected source. The role
starts in an empty read-only directory. Hidden paths, links and CLI instruction
files are refused. Treat head content as untrusted data.
The controller must check the adapter result, then call `proposals` with the
returned path-to-text dictionary. It rechecks head and file preimages. Only
the controller may apply the accepted edits under lock after rechecking paths,
run checks, commit, push, create or merge PRs, touch approval refs or deploy.
Do not pass raw output or proposed text to logging, notifications or errors.
Only fixed failure codes leave the boundary on cancellation or failure.

### Host requirements for a routed attempt

The owner may provision a private `~/.config/claude-build/roles` directory
(0700, no symlinks or group-writable parents). It needs reviewed, non-setuid
executables named `bwrap`, `bridge` and `claude` or `codex`. Verify each binary
against trusted release material before recording its digest. For each CLI,
write a 0600 `<provider>.sha256` file with the three lines in the exact format
and order of `sha256sum bwrap bridge <provider>` from that directory.
Keep these files outside repositories. The Linux host must allow unprivileged
user namespaces, isolated networking and the other requested bubblewrap flags.

The kit does **not** install a broker or grant network access. A compatible,
owner-approved transport must supply the pinned bridge and an owner-owned Unix
socket `<provider>.sock` in the same directory. The bridge runs in the isolated
namespace as `bridge probe|run <request-sha256> <role> -- <cli argv...>`. The
digest covers the sorted-key Python JSON encoding of the request. The broker
must bind that attempt to the controller's approved provider, model, effort,
role, cost limits and expiry. It must expose only that model transport through
`/model.sock`. Never forward account tokens, generic HTTP, tool calls, remote
shells or provider-side actions. A bridge could relay a CLI's supported local
endpoint over that socket to a controller-authenticated broker. If the CLI
cannot work in this mode, hold the attempt.

In `probe` the bridge must verify the exact CLI features, empty profiles and
tool restrictions, schema and broker policy without sending a model request.
Only exit 0 and exactly `ship-kit-role-v1 ready` followed by LF are accepted.
In `run` repeat these checks before executing the specified CLI with stdin
and a private event stream on stdout. No prompts or source enter the probe.
Unsupported flags, missing isolation or transport, and stale identity block
dispatch. Never substitute ambient keys or an unrestricted invocation.

The child sees a fresh home, scratch storage, private processes and network,
system libraries, the named CLI, the bridge, the schema and an empty
read-only work directory. It inherits no owner environment. These controls limit
accidental access on a trusted host. Another process with the same UID can
alter owner-managed pins, binaries, sockets, checkout or controller state.
Treat the owner, controller, transport, libraries and host as trusted. Do not
run hostile code or mutually untrusted jobs on this account. Keep routing
disabled when a task needs stronger protection.
