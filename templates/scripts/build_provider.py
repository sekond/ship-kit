"""Which development system runs a role of the build, and how a Codex session is started and read.

Claude Code and Codex both implement and both review. A pull request is reviewed by the provider that did
not write it, unless the build block names one. Gates, approval and merge are the loop's and do not differ.

Codex's own command sandbox does not start on the build host (it needs bubblewrap and user namespaces, which
the host denies), so a Codex session that runs commands runs with that sandbox off, inside the build
boundary and the system unit. That is the owner's decision per repository, in a file no session can reach.
"""
import json
import os
import re
import stat

NAMES = ("claude", "codex")
CONSENT = ".config/claude-build/codex-sessions"     # the owner's list, one repository folder per line
UNSANDBOXED = "--dangerously-bypass-approvals-and-sandbox"
# Variables Codex reads as settings of its own. With OPENAI_API_KEY and CODEX_API_KEY in its environment (one
# made-up key in both; which of the two it took was not separated) 0.169.0 signed in with that instead of the
# copied login. The program names CODEX_ACCESS_TOKEN next to them, and OPENAI_BASE_URL (neither tried). An
# issue that needs one is not Codex's to build.
OWN = ("OPENAI_", "CODEX_")
# The environment the loop built is the environment the session's commands get. Codex has a filter that drops
# every variable whose name holds KEY, SECRET or TOKEN, among them the key of the build's GitHub filter;
# whether that filter is on by default in this version was not determined, so the loop does not depend on it.
ENVIRONMENT = ("-c", "shell_environment_policy.inherit=all", "-c", "shell_environment_policy.ignore_default_excludes=true")
USAGE_LIMIT = re.compile(r"usage limit|rate limit|limit reached|hit your [\w -]*limit|try again (?:at|in) ", re.I)
QUIET = ("reasoning", "todo_list", "error")          # items that are neither an answer nor an action
MODEL = re.compile(r"[a-zA-Z0-9._:\[\]-]{1,160}")
# Of a session's record folder the loop reads at most this much. What it finds there and cannot read (a limit,
# a closed folder or file, a link, anything that is no file where the record belongs) makes the session one
# that acted. A record that is not there at all it cannot miss: that is a session that wrote none.
RECORD_ENTRIES, RECORD_BYTES, RECORD_FILE = 256, 8 << 20, 1 << 22


def other(name):
    return NAMES[1 - NAMES.index(name)]


def worker(config, env):
    """The provider that implements: BUILD_WORKER of this start, else build.worker_provider."""
    name = env.get("BUILD_WORKER") or config.get("worker_provider") or "claude"
    if name not in NAMES:
        raise ValueError(f"the worker's provider is `{name}`; it is claude or codex")
    return name


def reviewer(config, author):
    """The provider that reviews a pull request `author` wrote: the other one, unless
    build.reviewer_provider names one."""
    rule = config.get("reviewer_provider") or "other"
    if rule not in (*NAMES, "other"):
        raise ValueError(f"build.reviewer_provider is `{rule}`; it is other, claude or codex")
    return rule if rule in NAMES else other(author)


def needed(config, env, authors=()):
    """Every provider this run can give a role to. `authors` are the providers that already wrote a pull
    request of an earlier run: such an issue stays with its author."""
    writers = {worker(config, env), *authors}
    return writers | {reviewer(config, name) for name in writers} | ({"claude"} if config.get("advisor_model") else set())


def model(config, kind, name):
    return config[f"{kind}_model"] if name == "claude" else config.get("codex_model") or ""


def problem(config, env, home, repo, read, authors=()):
    """Why a Codex role cannot run here, or "". `read` is build_isolation.owner_list: the names on a list
    of the owner, and why a list does not count. With `authors` the question is about an issue one of
    them began, and the build block's reviewer is not the way out."""
    try:
        names = needed(config, env, authors)
    except ValueError as error:
        return str(error)
    if "codex" not in names:
        return ""
    if not model(config, "worker", "codex"):
        return "build.codex_model is empty, and a role of this build runs on Codex"
    try:
        login = json.loads((home / ".codex/auth.json").read_text(encoding="utf-8"))
        signed_in = isinstance(login.get("tokens"), dict)
    except (OSError, ValueError, AttributeError):
        login, signed_in = {}, False
    if not signed_in:
        return ("a role of this build runs on Codex, and Codex is not signed in with a subscription on this "
                "machine (~/.codex/auth.json holds no tokens). The loop never uses a key that is billed per use.")
    names, ignored = read(home / CONSENT)
    if ignored:
        return f"a role of this build runs on Codex, and the owner's list ~/{CONSENT} does not count: {ignored}."
    if repo not in names:
        return (f"a role of this build runs on Codex, and `{repo}` is not in ~/{CONSENT}. Codex's own command "
                "sandbox does not start on this machine, so the loop starts Codex with it off, inside the build "
                "boundary and the build unit: a session then reaches the build checkout, a copy of its own Codex "
                "login and the network, and neither the GitHub login nor another repository. Only the owner "
                f"allows that, with one line `{repo}` in that file." + ("" if authors else " To build without "
                "Codex set `reviewer_provider: claude` in the build block of .ship-kit.yml."))
    return ""


def prompt(text, system=""):
    """A Claude Code slash command and its appended instructions, as the task of a Codex session."""
    first, _, rest = text.partition("\n")
    match = re.fullmatch(r"/(issue|review) (\S.*)", first)
    if not match:
        raise ValueError("a Codex session runs /issue or /review")
    skill, arguments = match.groups()
    return "\n\n".join(part.strip() for part in (
        "This is one unattended session of an autonomous build. Nobody answers questions; work in the current "
        f"directory only. Read CLAUDE.md first. Then read .claude/skills/{skill}/SKILL.md and carry it out "
        f"exactly as if the command `/{skill} {arguments}` had been given: where it says $ARGUMENTS, read "
        f"`{arguments}`.",
        "The skill was written for Claude Code. A step that names something you do not have (the Skill, Agent "
        "or Task tool, another slash command, a plugin) you do yourself in this session when you can. When you "
        "cannot, leave that step out and say which one in the pull request or the review. That never covers a "
        "test, a check, a browser check or a review step: those you run.",
        "`gh` and `git` on PATH are the build's own. GitHub is reached through them and through nothing else; "
        "a call they refuse is not yours to make another way.",
        rest, system) if part.strip())


def command(text, name, checkout):
    """`--ignore-user-config`: nothing of the owner's Codex settings, hooks or MCP servers reaches a session."""
    return ["codex", "exec", "--json", "--ignore-user-config", "--skip-git-repo-check", UNSANDBOXED, *ENVIRONMENT,
            "--model", name, "-C", str(checkout), text]


def record(folder, thread):
    """(the models the session's own record names for `thread`, whether it records a tool call), read from
    its Codex home (`folder` is the home's descriptor) without following a link. The session could write
    that record, so the model confirms what the loop asked for and proves nothing by itself. The call
    matters because Codex prints no event for the commands it runs through its own script tool: without
    the record a session that worked and then met a usage limit would look as if it had done nothing."""
    found, acted, left = set(), False, {"entries": RECORD_ENTRIES, "bytes": RECORD_BYTES, "cut": False}
    if folder is None or not re.fullmatch(r"[0-9a-f-]{8,64}", thread or ""):
        return found, acted

    def entries(fd, depth):
        try:
            names = sorted(os.listdir(fd))
        except OSError:
            left["cut"] = True
            return
        left["cut"] |= len(names) > 64
        for name in reversed(names[-64:]):        # the newest day first: the session wrote its record today
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC | (os.O_DIRECTORY if depth else 0)
            if not depth and not (name.startswith("rollout-") and name.endswith(f"{thread}.jsonl")):
                continue
            if left["entries"] <= 0 or left["bytes"] <= 0:    # the session filled the folder: no more of it
                left["cut"] = True
                return
            left["entries"] -= 1
            try:
                child = os.open(name, flags, dir_fd=fd)
            except OSError:                       # closed, or a link where a folder or the record belongs
                try:                              # a plain file among the folders is nothing to read
                    plain = stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
                except OSError:
                    plain = False
                left["cut"] |= not (depth and plain)
                continue
            try:
                if depth:
                    yield from entries(child, depth - 1)
                elif stat.S_ISREG(os.fstat(child).st_mode):
                    data = os.read(child, min(RECORD_FILE, left["bytes"]))
                    left["bytes"] -= len(data)
                    left["cut"] |= left["bytes"] <= 0 or len(data) == RECORD_FILE
                    yield data.decode(errors="replace")
                else:                             # a folder or a pipe under the record's name
                    left["cut"] = True
            finally:
                os.close(child)

    try:
        top = os.open("sessions", os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=folder)
    except FileNotFoundError:                     # a session that ended before Codex wrote anything
        return found, acted
    except OSError:
        return found, True
    try:
        for text in entries(top, 3):                  # sessions/<year>/<month>/<day>/rollout-*.jsonl
            for line in text.split("\n"):             # a line cut off at the read limit does not parse
                try:
                    event = json.loads(line)
                    kind, payload = event.get("type"), event["payload"]
                    name = payload.get("model") if kind == "turn_context" else None
                    acted |= kind == "response_item" and str(payload.get("type")).endswith("_call")
                except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                    continue
                if isinstance(name, str) and MODEL.fullmatch(name):
                    found.add(name)
    finally:
        os.close(top)
    return found, acted or left["cut"]            # a folder too full to read is not one of a session that did nothing


class Stream:
    """`codex exec --json` read the way build_claude.Stream reads Claude Code: an answer counts only when the
    one turn completed after it, and an event this does not recognise is a failure, never a success and never
    a usage-limit wait. An item of a kind this does not know is something the session did: Codex names new
    kinds of work from one version to the next, and none of them is an answer."""
    cost = None                                       # Codex reports tokens, no cost: build_ceiling.py counts the budget

    def __init__(self, raw):
        self.text, self.stderr, self.models, self.thread = [], [], set(), ""
        self.invalid = self.acted = False
        self.failed, self.said, turns, done, answer, last = "", "", 0, 0, None, ""
        for line in raw.split("\n"):                  # not splitlines(): JSON may hold U+2028 or U+0085 in a string
            if not line.lstrip().startswith("{"):
                if line.strip():
                    self.stderr.append(line)
                    self.text.append(line)
                continue
            try:
                event = json.loads(line)
                kind = event["type"]
                if kind == "thread.started":
                    self.thread = str(event["thread_id"])
                elif kind == "turn.started":
                    turns, answer = turns + 1, None
                elif kind in ("item.started", "item.updated", "item.completed"):
                    item = event["item"]
                    if item["type"] == "agent_message":
                        if kind == "item.completed":
                            answer = str(item["text"])
                            self.text.append(answer)
                    elif item["type"] == "error":
                        self.text.append(str(item.get("message") or ""))
                    elif not isinstance(item["type"], str):
                        raise ValueError
                    elif item["type"] not in QUIET:   # a command, a file change, a tool call, a search, ...
                        self.acted = True
                        if kind == "item.completed":
                            self.text.append(f"$ {item.get('command') or item['type']}"[:2000])
                elif kind == "turn.completed":
                    done, self.failed = done + 1, ""
                elif kind == "turn.failed":
                    self.failed, answer = str(event["error"]["message"]) or "the turn failed", None
                elif kind == "error":             # also Codex's reconnect notices: final only when no turn completes after it
                    self.said = str(event["message"])
                    self.text.append(self.said)
                else:
                    raise ValueError
                last = kind
            except (ValueError, KeyError, TypeError, RecursionError):
                self.invalid = True
                self.text.append(line[:2000])
        self.completed = not self.invalid and not self.failed and turns == done == 1 and last == "turn.completed"
        self.results = ([{"type": "result", "subtype": "success", "is_error": False, "result": answer}]
                        if self.completed and answer is not None else [])

    def diagnostics(self, code, minutes, redact):
        said = self.failed or self.said or "\n".join(self.stderr[-60:])
        error = (f"timed out after {minutes:g} min" if code is None else
                 self.failed or (f"exited with {code}: {said[-300:]}".rstrip(": ") if code else "")
                 or ("" if self.completed else f"the Codex session ended without a completed turn: {said[-300:]}"))
        retry = code is not None and code >= 0 and not self.acted and not self.invalid and not self.completed
        limit = said if error and retry and USAGE_LIMIT.search(said) else ""
        tail = "\n".join(redact("\n".join(self.text)).splitlines()[-40:])[-6000:]
        return redact(error), limit, tail, 0

    def refused(self, code):
        return False
