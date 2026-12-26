"""A provider's configuration folder for one session of the build (Claude Code's, or Codex's).

A session never gets the owner's own folder (~/.claude): what Claude Code writes there, the owner's
sessions run or read later (shell snapshots, session environments, history, transcripts, memory). It gets
a fresh folder under .build of the main checkout that holds
  - links to what the owner maintains and a session only reads (instructions, rules, skills, plugins),
  - a copy of settings.json that points Claude Code at the build's own temp folder, at no memory and at
    no advisor model,
  - a copy of the login, reduced to the provider's own token.
The folder is deleted when the session ends. Claude Code renews its login by replacing the file, so a
link to the owner's file would not survive a renewal, and a renewed token that only the session holds
would log the owner out. The loop therefore carries a renewal over, in both directions, while the session
runs. A session can thereby replace or break the login it runs on, and reach nothing else.

The loop never opens a path in that folder by name: a session, or a process it left behind, may put a
link there at any time. It keeps the folder's descriptor and opens its own files through it, without
following links.
"""
import json
import os
import secrets
import shutil
import stat
import threading
from pathlib import Path

LIMIT = 256 * 1024
CLAUDE = {"folder": ".claude", "variable": "CLAUDE_CONFIG_DIR", "login": ".credentials.json",
          "keys": ("claudeAiOauth",), "settings": "settings.json",
          "shared": ("CLAUDE.md", "rules", "skills", "agents", "commands", "plugins", "output-styles",
                     "keybindings.json")}
# Codex: its program lives in the owner's folder (packages). Nothing of the owner's settings, hooks or
# history is shared, and a key that is billed per use (OPENAI_API_KEY) is never copied. `also` goes to the
# session with the token; only `renewed` comes back with it: `auth_mode` says how the owner's own Codex
# signs in, and a session must not set it to the billed key that stays in the owner's file. `hidden`: Codex
# offers every skill in ~/.agents/skills to a session, and the owner's are entry points to other ways of
# building ("plan or implement a requested change"); a build session follows the repository's skill.
CODEX = {"folder": ".codex", "variable": "CODEX_HOME", "login": "auth.json", "keys": ("tokens",),
         "also": ("auth_mode", "last_refresh"), "renewed": ("last_refresh",), "shared": ("packages",),
         "hidden": (".agents",)}


def _read(name, folder=None):
    """The JSON object in a regular file of at most LIMIT bytes, else None. In a session's folder (`folder`
    is its descriptor) never through a link."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | (os.O_NOFOLLOW if folder is not None else 0),
                     dir_fd=folder)
    except OSError:
        return None
    try:
        item = os.fstat(fd)
        if not stat.S_ISREG(item.st_mode) or item.st_size > LIMIT:
            return None
        data = json.loads(os.read(fd, LIMIT + 1).decode())
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, RecursionError):   # a session writes its copy: anything may be in it
        return None
    finally:
        os.close(fd)


def _write(name, data, folder=None):
    """Replace a file the way the providers do: a new private file, renamed over the old one."""
    temp = f"{name}.{secrets.token_hex(6)}"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out)
        os.rename(temp, name, src_dir_fd=folder, dst_dir_fd=folder)
    except OSError:
        try:
            os.unlink(temp, dir_fd=folder)
        except OSError:
            pass
        raise


class Home:
    def __init__(self, base, owner, spec=CLAUDE, temp=None, interval=5.0):
        self.base, self.owner, self.spec = Path(base), Path(owner) / spec["folder"], spec
        self.temp, self.interval, self.last, self.fd = temp, interval, None, None
        self.path = self.base / secrets.token_hex(8)

    # ---- the login

    def _picked(self, data):
        """Only the provider's own token: the file may hold other logins of the owner."""
        if data is None or any(not isinstance(data.get(key), dict) for key in self.spec["keys"]):
            return None
        plain = {key: data[key] for key in self.spec.get("also", ()) if isinstance(data.get(key), str)}
        return {key: data[key] for key in self.spec["keys"]} | plain

    def sync(self):
        """Carry a renewed login over. The owner's wins when both changed."""
        if self.last is None:
            return
        whole = _read(self.owner / self.spec["login"])
        theirs, mine = self._picked(whole), self._picked(_read(self.spec["login"], self.fd))
        if theirs is None or mine is None or theirs == mine:
            return
        if theirs != self.last:
            _write(self.spec["login"], theirs, self.fd)
            self.last = theirs
        elif mine != self.last:
            back = {key: mine[key] for key in (*self.spec["keys"], *self.spec.get("renewed", ())) if key in mine}
            _write(str(self.owner / self.spec["login"]), {**whole, **back})
            self.last = mine

    def _watch(self):
        while not self.done.wait(self.interval):
            try:
                self.sync()
            except Exception:  # noqa: BLE001 — a session's file never ends the thread that carries the login
                pass

    # ---- the folder

    def __enter__(self):
        self.base.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path.mkdir(mode=0o700)
        self.fd = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        for name in self.spec["shared"]:
            if (self.owner / name).exists():
                os.symlink(self.owner / name, name, dir_fd=self.fd)
        settings = _read(self.owner / self.spec["settings"]) if self.spec.get("settings") else None
        if settings is not None:
            settings.pop("autoMemoryDirectory", None)        # the owner's memory is not a session's to read or write
            settings.pop("advisorModel", None)               # one model per session: the one the build names
            if self.temp and isinstance(settings.get("env"), dict) and "CLAUDE_CODE_TMPDIR" in settings["env"]:
                settings["env"]["CLAUDE_CODE_TMPDIR"] = str(self.temp)
            _write(self.spec["settings"], settings, self.fd)
        self.last = self._picked(_read(self.owner / self.spec["login"]))
        if self.last is not None:
            _write(self.spec["login"], self.last, self.fd)
        self.done = threading.Event()
        self.watcher = threading.Thread(target=self._watch, daemon=True)
        self.watcher.start()
        return self

    def rows(self):
        """What the boundary opens for this session: its folder, and the owner's shared entries to read."""
        return [(str(self.path), "rw")] + [(str(self.owner / name), "ro") for name in self.spec["shared"]]

    def env(self):
        return {self.spec["variable"]: str(self.path)}

    def __exit__(self, *exc):
        self.done.set()
        self.watcher.join()
        try:
            self.sync()
        except Exception:  # noqa: BLE001 — the folder is deleted whatever a session left in it
            pass
        os.close(self.fd)
        shutil.rmtree(self.path, ignore_errors=True)


def sweep(base):
    """Folders a stopped run left behind."""
    for entry in Path(base).glob("*"):
        shutil.rmtree(entry, ignore_errors=True)
