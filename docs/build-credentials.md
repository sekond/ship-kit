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
command the loop runs in the build checkout starts inside the build boundary
([build_boundary.py](../templates/scripts/build_boundary.py)): an allow-list of paths that the kernel
enforces with Landlock for the process and all its children. It needs no extra account and no root.
The loop refuses to start (exit 7) when it cannot set the boundary up: a kernel without Landlock
ABI 3, a login in the origin URL, a path it cannot prepare.

| | A session |
| --- | --- |
| Reads and writes | the build checkout (`.claude/worktrees/build`), the build's own caches and temp folders (`~/.cache/claude-build/<repo>`), its provider folder for this one session, `/tmp` |
| Reads only | system folders; installed tools (`~/.local/bin`, `~/.local/lib`, `~/.local/node*`, `~/.local/share/{uv,claude,pnpm}`, `~/.npm-global`, `~/.nvm`, `~/.cargo/bin`, `~/.rustup`, `~/.pyenv`, `~/.bun`, `~/go`, `~/.cache/ms-playwright`); the owner's settings for them (`~/.gitconfig`, `~/.gitignore_global`, `~/.config/git/{config,ignore,attributes}`, `~/.npmrc`, `~/.config/pip`, `~/.config/uv`); the owner's instructions for agents (`~/.agents`, `~/claude-config/home`, and of `~/.claude` only `CLAUDE.md`, rules, skills, agents, commands, plugins, output styles and key bindings); the main checkout's `.git` |
| Cannot open | everything else, among it the GitHub login (`~/.config/gh`), git's and cargo's stored logins, `~/.config/claude-build`, the main checkout's files and `.env`, other repositories, shell start-up files, `~/.cache`, `~/.npm`, the owner's `~/.claude` (history, transcripts, shell snapshots, memory) and `~/.claude.json`, the other provider's folder |

`build.boundary_read` and `build.boundary_write` in `.ship-kit.yml` add paths a project needs. No
rule lies below a folder a session can write: whoever writes a folder can replace an entry in it with
a link, and the rule would then cover the link's target.

Three things keep what a session wrote away from the owner's logins and the owner's own sessions.

**A checkout of its own.** `.claude/worktrees/build` is a repository, not a linked worktree. It
borrows the main checkout's objects and mirrors its remote-tracking branches and approval refs. A
session's commits, refs, git config and hooks stay in it. To publish, the loop takes the commit the
way git takes commits from a stranger: a confined `git upload-pack` reads the checkout, the loop's
git receives a pack, checks every object and pushes the commit by its ID from the main checkout with
hooks off. The git that carries the login never opens a path a session can write. A build folder left
by an older kit (a linked worktree) is removed at the first start.

**A provider folder of its own** ([build_home.py](../templates/scripts/build_home.py)). A session
gets a fresh folder under `.build/home` instead of `~/.claude`: links to the owner's instructions,
rules, skills and plugins, a copy of `settings.json` without the memory folder, and a copy of the
login reduced to Claude's own token. The folder is deleted when the session ends. Claude Code renews
a login by replacing the file, so the loop carries a renewed token over in both directions while the
session runs; it opens the session's copy without following links. Build sessions therefore do not
read or write the owner's memory.

**GitHub through the loop.** A session holds no GitHub login. Its `gh` and its `git push` and
`git fetch` are [build_broker.py](../templates/scripts/build_broker.py): the call goes to the loop,
which runs it with the owner's login when it is on the list for the session's role, and refuses it
with a reason otherwise. The loop builds the command anew from what it understood. It opens no file a
session names: the session's side sends the text of a body or field file, and the loop passes a copy
of its own.

- Every role reads its repository: issues, pull requests, checks, run logs, `GET` on `repos/<repo>/...`.
- The worker comments on and labels its issue, opens and edits the pull request of `issue-N`, and pushes
  `issue-N`. Never forced, never another branch.
- The reviewer posts its review on its pull request, labels it, sets its milestone, and files, edits or
  comments on follow-up issues. It cannot edit an approved issue.
- The advisor comments on the issue.
- Nobody merges, closes, deletes, starts workflows, reads secrets or reaches another repository.

What remains, on one account:

- A session holds a copy of its own provider's token and has network access. It can use that token,
  send it elsewhere, or replace the owner's with a broken one through the renewal.
- The build's caches and the checkout's ignored files outlive a session. A worker can leave something
  there that a reviewer's session or a configured check runs later, inside the same boundary. The
  checks on GitHub do not share them.
- A session reads the owner's settings for git, npm, pip and uv. A registry token or a URL with a
  password in one of them is readable: keep those out of the files listed above.
- A process that leaves its process group outlives its session. It stays inside the boundary.
- A session reaches every network service the unit does not hide.

The system unit's limits still apply around all of it.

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
