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
The loop refuses to start (exit 7) when it cannot confine a session: a kernel without Landlock
ABI 3, a login in the main checkout's `.git/config`, a path it cannot prepare, or a socket in reach
through which a session could have a program started outside the boundary (the loop was started
outside its unit; see "What remains").

What a session can open:

| | Paths |
| --- | --- |
| Read and write | the build checkout (`.claude/worktrees/serial`); the build's own caches and temp folders (`~/.cache/claude-build/<repo>`); its provider folder for this one session; `/tmp`, `/proc`, `/dev/shm`; the device files `/dev/null`, `zero`, `full`, `random`, `urandom`, `tty` |
| Read only | system folders (`/usr`, `/bin`, `/sbin`, `/lib*`, `/etc`, `/opt`, `/var`, `/snap`, `/sys`, `/run`); installed tools (`~/.local/bin`, `~/.local/lib`, `~/.local/node*`, `~/.local/share/uv/{python,tools}`, `~/.local/share/{claude,pnpm}`, `~/.npm-global`, `~/.nvm`, `~/.cargo/bin`, `~/.rustup`, `~/.pyenv`, `~/.bun`, `~/go`, `~/.cache/ms-playwright`); the owner's git settings (`~/.gitconfig`, `~/.gitignore_global`, `~/.config/git/{config,ignore,attributes}`); the owner's instructions for agents (`~/.agents`, which a Codex session does not get; `~/claude-config/home`, and of `~/.claude` only `CLAUDE.md`, rules, skills, agents, commands, plugins, output styles and key bindings); the main checkout's `.git` |
| Nothing else | among it the GitHub login (`~/.config/gh`), `~/.config/claude-build`, the main checkout's files and `.env`, other repositories, shell start-up files, `~/.cache`, `~/.npm`, `~/.npmrc`, pip's and uv's settings and stored logins, git's and cargo's stored logins, the owner's `~/.claude` (history, transcripts, shell snapshots, memory) and `~/.claude.json`, the other provider's folder, and the rest of `/dev`: the owner's open terminals (`/dev/pts`) |

`build.boundary_read` and `build.boundary_write` in `.ship-kit.yml` add paths a project needs, for
example a package manager's settings file. No rule lies below a folder a session can write: whoever
writes a folder can replace an entry in it with a link, and the rule would then cover the link's
target. A session has no pseudo-terminals, because `/dev/pts` cannot be opened for its own terminals
without the owner's.

Opening is what Landlock decides. It does not cover `chmod`, `chown`, `stat` or connecting to a unix
socket, and the boundary restricts no network. "What remains" below says what follows from that.

Between two steps the loop leaves nothing of one session to the next but the commit.

**No process a session started outlives it.** Each command inside the boundary runs under a parent
that adopts whatever the command leaves behind, including a process that left its session and
process group, and stops and kills all of it when the command ends. The loop does the same before
every checkout and around every session, for what outlived a killed command. This covers what the
session started itself. A program that something else starts on a session's request is the subject
of the socket check below.

**A checkout of its own, made anew.** `.claude/worktrees/serial` is a repository, not a linked
worktree. It borrows the main checkout's objects and mirrors its remote-tracking branches and approval
refs. Its git metadata is deleted and made again before every step, so no ref, setting, hook or
replaced object of an earlier session is left. Before a reviewer or an advisor the folder is emptied
altogether: they get the pushed commit and no file a worker left, ignored ones included. A worker
keeps its files between its own sessions (installed dependencies). To publish, the loop takes the
commit the way git takes commits from a stranger: a confined `git upload-pack` reads the checkout,
the loop's git receives a pack, checks every object and pushes the commit by its ID from the main
checkout with hooks off. The git that carries the login never opens a path a session can write.
The standing rules a reviewer is given are read in the main checkout, and the approved files in the
build checkout are read inside the boundary with a time limit.

**Temp folders and caches per role.** A worker, a reviewer and an advisor each have their own below
`~/.cache/claude-build/<repo>`. A reviewer's and an advisor's are emptied before each session, so a
review installs its dependencies afresh. A worker's temp folders are emptied, its caches stay.

**A provider folder of its own** ([build_home.py](../templates/scripts/build_home.py)). A session
gets a fresh folder under `.build/home` instead of `~/.claude`: links to the owner's instructions,
rules, skills and plugins, a copy of `settings.json` without the memory folder and the advisor
model, and a copy of the login reduced to Claude's own token. The folder is deleted when the session
ends. Claude Code renews
a login by replacing the file, so the loop carries a renewed token over in both directions while the
session runs; it opens the session's copy without following links. Build sessions therefore do not
read or write the owner's memory.

**GitHub through the loop.** A session holds no GitHub login. Its `gh` and its `git push` and
`git fetch` are [build_broker.py](../templates/scripts/build_broker.py): the call goes to the loop,
which runs it with the owner's login when it is on the list for the session's role, and refuses it
with a reason otherwise. Each session has a key of its own; a call without it is refused, so neither a
process of an earlier session nor a session of another repository's build gets an answer. The loop
builds the command anew from what it understood. It opens no file a session names: the session's
side sends the text of a body or field file, and the loop passes a copy of its own.

- Every role reads its repository: issues, pull requests, checks, run logs, `GET` on `repos/<repo>/...`.
- The worker comments on and labels its issue, opens and edits the pull request of `issue-N`, and pushes
  `issue-N`. Never forced, never another branch. A commit that changes `.github/workflows/` or
  `.github/actions/` is pushed only when the approved issue names those files on its `Files:` line.
- The reviewer posts its review on its pull request, labels it, sets its milestone, and files, edits or
  comments on follow-up issues. It cannot edit an approved issue.
- The advisor comments on the issue.
- Nobody merges, closes, deletes, dispatches a workflow, reads secrets or reaches another repository.

**Codex.** A Codex session runs inside the same boundary with its own command sandbox off, because
that sandbox cannot start on the build host. The loop does this only for a repository the owner
listed in `~/.config/claude-build/codex-sessions`. Its folder holds a copy of the subscription login
and never a key that is billed per use. Codex signed in with a key from its environment instead
(`OPENAI_API_KEY` and `CODEX_API_KEY`, seen with one made-up key in both), and its program names
`CODEX_ACCESS_TOKEN` next to them (not tried), so an issue that needs a variable named
`OPENAI_…` or `CODEX_…` is not given to Codex. Of a renewed login only the tokens and the time of the
renewal come back into the owner's file, never how the owner's own Codex signs in (`auth_mode`). It
does not get the owner's personal skills in `~/.agents`, which are entry points to other ways of
building.

### What remains

On one account, the boundary does not make a session harmless. A session that tries can still do
the following.

- **Use its provider's token.** It holds a copy and has network access: it can use the token, send it
  elsewhere, or have the loop carry a different one into the owner's login file (a broken one, or
  another account's) through the renewal.
- **Run in the reviewer's session, through the pull request.** A reviewer runs the tests and the
  application of the commit it reviews. That code runs with the reviewer's rights: it could post or
  alter the review. The reviewer reads the diff first, the loop accepts exactly one review with the
  marker it gave, and the required checks must be green on the same commit.
- **Run on the repository's runners.** A pushed commit is run by the repository's existing workflows,
  with their permissions, outside the boundary. On a self-hosted runner that is another account on
  the same machine.
- **Change file modes and owners' groups** of files it cannot open (`chmod` is not covered): it can
  make the owner's files unusable, or readable for other accounts on the machine. Together with the
  point above, code it pushed could then read them as the runner's account. Only the unit can close
  this, by mounting the home folder read-only except for the build's own paths.
- **Connect to unix sockets.** Landlock does not decide a connect, so whatever listens on a socket the
  owner's account may use can be asked to act outside the boundary. Through the owner's service
  manager, session bus or a container daemon a session could have a program started that is not
  confined and does not end with the session. The build unit hides those sockets, and the loop
  checks before it starts: where the owner's runtime folder (`/run/user/<uid>`) or the socket of
  containerd, Podman, LXD or Incus is reachable it starts no session (exit 7). Docker's socket is
  hidden by the unit and not yet part of that check. Not hidden today: the system bus, and
  Tailscale's socket where the owner is its operator.
- **Read and write `/dev/shm`**, which programs need for locks, and with it other programs' files
  there.
- **Reach the network** and every service on the machine's own addresses.

The first three hold for any build that runs code. The last four are closed by the build unit, not
by this kit: a read-only home, a private `/dev/shm`, the two sockets hidden. Until the unit does
that, keep work whose issues or dependencies are not trusted off this machine.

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
