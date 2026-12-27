"""The build's host files (host/): the unit template passes the check every repository runs before a
build, the folder names no machine, and the installer writes only where it is told.

Nothing here needs systemd, root or a network: the tests read the files and run the installer's test form.
"""
import getpass
import importlib.machinery
import importlib.util
import os
import re
import signal
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from rendered import ROOT

KIT = Path(__file__).resolve().parent.parent
HOST = KIT / "host"
UNIT = HOST / "claude-build-serial@.service"
RULE = HOST / "50-claude-build-serial.rules"
INIT = HOST / "claude-build-init"
INSTALLER = HOST / "install-build-unit"
SIZES = {"K": 2**10, "M": 2**20, "G": 2**30}


def isolation():
    spec = importlib.util.spec_from_file_location("isolation_host", ROOT / "scripts/build_isolation.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def installer():
    loader = importlib.machinery.SourceFileLoader("install_build_unit", str(INSTALLER))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True       # no host/__pycache__ from a test
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


def account(tmp_path):
    return SimpleNamespace(pw_name="builder", pw_uid=1234, pw_gid=1234, pw_dir=str(tmp_path / "account"))


def rendered_unit(tmp_path, template=None):
    owner = account(tmp_path)
    tool = installer()
    filled = tool.values(owner.pw_name, owner.pw_dir, str(owner.pw_uid), str(KIT))
    return tool.render(UNIT.read_text() if template is None else template, filled)


def shown(text, name):
    """What `systemctl show` reports for instance `name` of this unit file, as far as `validate` reads it.

    A setting the file does not hold gets systemd's default. What only a running system knows (the unit is
    loaded, not running, needs no reload) is put in as the idle state `validate` expects before a start.
    """
    settings, section = {}, ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line
        elif section == "[Service]" and line and not line.startswith("#"):
            key, value = line.split("=", 1)
            if value:
                settings.setdefault(key, []).append(value.replace("%i", name))
            else:                                   # an empty assignment clears what the lines before it set
                settings[key] = []

    def one(key, default=""):
        return (settings.get(key) or [default])[-1]

    def size(key):
        value = one(key, "infinity")
        return str(int(value[:-1]) * SIZES[value[-1]]) if value[-1] in SIZES else value

    command = one("ExecStart")
    env = one("EnvironmentFile")
    return {
        "LoadState": "loaded", "ActiveState": "inactive", "NeedDaemonReload": "no",
        "FragmentPath": "/" + dict((s, t) for s, t, _ in installer().FILES)[UNIT.name],
        "User": one("User"), "Group": one("Group"), "SupplementaryGroups": " ".join(settings.get("SupplementaryGroups", [])),
        "WorkingDirectory": one("WorkingDirectory"), "Type": one("Type", "simple"), "Restart": one("Restart", "no"),
        "NoNewPrivileges": one("NoNewPrivileges", "no"), "PrivateTmp": one("PrivateTmp", "no"),
        "PrivatePIDs": one("PrivatePIDs", "no"), "KillMode": one("KillMode", "control-group"),
        "MemoryMax": size("MemoryMax"), "MemorySwapMax": size("MemorySwapMax"), "TasksMax": one("TasksMax", "4915"),
        "EnvironmentFiles": (f"{env.lstrip('-')} (ignore_errors={'yes' if env.startswith('-') else 'no'})" if env else ""),
        "ExecStart": (f"{{ path={command.lstrip('-').split()[0]} ; argv[]={command.lstrip('-')} ; "
                      f"ignore_errors={'yes' if command.startswith('-') else 'no'} ; start_time=[n/a] ; "
                      "stop_time=[n/a] ; pid=0 ; code=(null) ; status=0/0 }") if command else "",
        "ReadOnlyPaths": " ".join(settings.get("ReadOnlyPaths", [])),
        "InaccessiblePaths": " ".join(settings.get("InaccessiblePaths", [])),
    }


def test_the_unit_template_passes_the_check_before_a_build(tmp_path):
    mod = isolation()
    mod.validate(account(tmp_path), shown(rendered_unit(tmp_path), mod.NAME))


# Each of these lines, taken out of the template, is a unit `validate` refuses.
NEEDED = [
    "Type=exec", "User=@USER@", "WorkingDirectory=@HOME@/repos/%i",
    "EnvironmentFile=@HOME@/.config/claude-build/%i.env",
    "ExecStart=/usr/bin/python3 /usr/local/libexec/claude-build-init /usr/bin/python3 "
    "@HOME@/repos/%i/scripts/build_serial.py ${MILESTONE}",
    "NoNewPrivileges=yes", "PrivateTmp=yes", "PrivatePIDs=yes",
    "InaccessiblePaths=/run/docker.sock", "InaccessiblePaths=-/run/containerd",
    "InaccessiblePaths=-/run/lxd-installer.socket", "InaccessiblePaths=-/var/snap/lxd/common/lxd",
    "InaccessiblePaths=@HOME@/server", "InaccessiblePaths=/run/user/@UID@", "InaccessiblePaths=-@HOME@/.ssh",
    "InaccessiblePaths=-@HOME@/.orca", "InaccessiblePaths=-@HOME@/.orca-remote",
    "ReadOnlyPaths=@HOME@/repos/claude-config", "ReadOnlyPaths=-@HOME@/.config/systemd",
    "MemoryMax=3G", "MemorySwapMax=512M",
]
# systemd's own default already is what `validate` asks for, so these are refused when changed, not when
# missing. The template still states them: the unit should not depend on a default.
STATED = [("Restart=no", "Restart=on-failure"), ("KillMode=control-group", "KillMode=process"),
          ("TasksMax=1024", "TasksMax=infinity")]
# What [Service] holds beyond the check: the three above, and lines `validate` does not read. A line that is
# in neither list (an ExecStartPre=, say) has no business in the template.
BEYOND = [
    "Restart=no", "Environment=PATH=@HOME@/.local/bin:@HOME@/.npm-global/bin:/usr/local/bin:/usr/bin:/bin",
    "Environment=TMPDIR=@HOME@/.cache/tmp", "Environment=CLAUDE_CODE_TMPDIR=@HOME@/.cache/claude-tmp",
    "ReadOnlyPaths=@KIT@", "TasksMax=1024", "OOMPolicy=continue", "KillMode=control-group", "TimeoutStopSec=30",
]


def without(line, replacement=None):
    lines = UNIT.read_text().splitlines()
    assert lines.count(line) == 1, f"the template holds {line!r} {lines.count(line)} times"
    at = lines.index(line)
    lines[at:at + 1] = [] if replacement is None else [replacement]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("line", NEEDED)
def test_a_protection_taken_out_of_the_template_is_refused(tmp_path, line):
    mod = isolation()
    with pytest.raises(ValueError):
        mod.validate(account(tmp_path), shown(rendered_unit(tmp_path, without(line)), mod.NAME))


@pytest.mark.parametrize("line, changed", STATED)
def test_a_stated_default_that_is_changed_is_refused(tmp_path, line, changed):
    mod = isolation()
    with pytest.raises(ValueError):
        mod.validate(account(tmp_path), shown(rendered_unit(tmp_path, without(line, changed)), mod.NAME))


def test_every_line_the_check_reads_is_covered_above(tmp_path):
    """A line of [Service] that `validate` refuses the unit without is in NEEDED, so a new required line
    cannot arrive without its test; the rest is what the template holds beyond the check."""
    mod = isolation()
    service = UNIT.read_text().split("[Service]\n", 1)[1].splitlines()
    refused, kept = [], []
    for line in (row for row in service if row and not row.startswith("#")):
        try:
            mod.validate(account(tmp_path), shown(rendered_unit(tmp_path, without(line)), mod.NAME))
            kept.append(line)
        except ValueError:
            refused.append(line)
    assert refused == NEEDED
    assert kept == BEYOND
    sections = [line for line in UNIT.read_text().splitlines() if line.startswith("[")]
    assert sections == ["[Unit]", "[Service]"]          # no [Install]: an instance is started, never enabled


@pytest.mark.parametrize("cleared", ["InaccessiblePaths=", "ReadOnlyPaths=", "EnvironmentFile=", "ExecStart="])
def test_a_line_that_clears_a_protection_is_refused(tmp_path, cleared):
    mod = isolation()
    with pytest.raises(ValueError):
        mod.validate(account(tmp_path), shown(rendered_unit(tmp_path, UNIT.read_text() + cleared + "\n"), mod.NAME))


def test_a_build_cannot_write_the_checkout_the_installer_reads(tmp_path):
    # The installer runs as root and renders what this checkout holds. `validate` does not ask for this line.
    assert "ReadOnlyPaths=@KIT@" in UNIT.read_text().splitlines()
    assert f"ReadOnlyPaths={KIT}" in rendered_unit(tmp_path).splitlines()


def test_the_installer_puts_the_files_where_the_check_looks():
    mod, targets = isolation(), {source: "/" + target for source, target, _ in installer().FILES}
    assert targets[UNIT.name] == mod.TEMPLATE.as_posix()
    assert targets[INIT.name] == mod.INIT.as_posix()
    command = next(line for line in UNIT.read_text().splitlines() if line.startswith("ExecStart="))
    assert f" {mod.INIT} " in command


RULE_CODE = """\
polkit.addRule(function(action, subject) {
if (action.id != "org.freedesktop.systemd1.manage-units" || subject.user != "@USER@") {
return polkit.Result.NOT_HANDLED;
}
var unit = action.lookup("unit") || "";
var verb = action.lookup("verb") || "";
if (/^claude-build-serial@[A-Za-z0-9_.-]+\\.service$/.test(unit) &&
(verb == "start" || verb == "stop" || verb == "restart")) {
return polkit.Result.YES;
}
return polkit.Result.NOT_HANDLED;
});
"""


def test_the_rule_allows_the_build_units_and_nothing_else():
    """No test here can run the rule, so its code is compared word for word: any change to who may do what
    to which unit has to be made in two places."""
    code = [line.strip() for line in RULE.read_text().splitlines() if line.strip() and not line.strip().startswith("//")]
    assert code == RULE_CODE.splitlines()
    mod = isolation()
    pattern = re.search(r"if \(/\^(.+?)\$/\.test\(unit\)", RULE_CODE)[1]
    assert re.fullmatch(pattern, mod.UNIT)
    for other in ("docker.service", "claude-build-serial@.service", mod.UNIT + ".d", "x-" + mod.UNIT,
                  "claude-build-serial@a/b.service", "claude-build-serial@a b.service"):
        assert not re.fullmatch(pattern, other), other
    rule = installer().render(RULE.read_text(), installer().values("builder", "/h", "7", "/k"))
    assert 'subject.user != "builder"' in rule


# --- no machine is named ---------------------------------------------------------------------------------

LEAKS = {
    "a home folder": re.compile(r"/(?:home|Users|root)/[\w.-]+|~[a-z_][\w-]*"),
    "an address": re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])|\b(?:[0-9a-f]{1,4}:){3,}[0-9a-f:]+\b"
                             r"|(?<![\w:])(?:[0-9a-f]{1,4}:)+:(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*)?(?![\w:])", re.I),
    "a machine's name": re.compile(r"\b[\w-]+\.(?:ts\.net|local|lan|internal|home\.arpa)\b|\bDESKTOP-\w+|\bLAPTOP-\w+", re.I),
    # an absolute path with one of the home folder's own folders in it: those are written from @HOME@, ~ or %h
    "a path below the home folder that is not written with its placeholder":
        re.compile(r"""(?:^|(?<=[\s"'=:,(`]))/(?:[^\s"'=:,()`]*/)?(?:repos|server|\.config|\.cache|\.local|\.ssh|\.npm-global)(?![\w-])"""),
}
GENERIC = {"runner", "root", "ubuntu", "user", "owner", "builder", "localhost", "build", "claude", "admin"}


def host_files():
    files = sorted(path for path in HOST.iterdir() if path.is_file())
    assert {UNIT, RULE, INIT, INSTALLER, HOST / "README.md"} <= set(files)
    return files


@pytest.mark.parametrize("what", LEAKS)
def test_no_file_under_host_names_a_machine(what):
    found = [f"{path.name}:{n}: {line.strip()}" for path in host_files()
             for n, line in enumerate(path.read_text().splitlines(), 1) if LEAKS[what].search(line)]
    assert not found, f"{what} in host/:\n" + "\n".join(found)


def test_the_leak_patterns_find_what_they_are_for():
    hits = {"a home folder": ["User=x in /home/someone/repos", "see ~someone/notes", "/Users/someone"],
            "an address": ["Environment=PEER=100.64.0.7", "at 192.168.1.20", "fd7a:115c:a1e0::1", "to fd00::5", "fe80::"],
            "a machine's name": ["ssh box.tail1234.ts.net", "DESKTOP-AB12CD3", "nas.local"],
            "a path below the home folder that is not written with its placeholder":
                ["InaccessiblePaths=/srv/x/server", "ReadOnlyPaths=/data/repos/thing", "cd /mnt/.config/x"]}
    for what, lines in hits.items():
        for line in lines:
            assert LEAKS[what].search(line), (what, line)
    for fine in ("InaccessiblePaths=@HOME@/server", "~/repos/ship-kit/host/kit-report.timer", "%h/.local/state",
                 "systemd 257", "version 1.77.0", "tests/x.py::test_y", "at 06:40:00", "std::move", "Environment=TMPDIR=@HOME@/.cache/tmp", "~/.config/systemd/user"):
        assert not any(pattern.search(fine) for pattern in LEAKS.values()), fine


def test_no_file_under_host_names_this_machine_or_this_account():
    """The patterns above cannot know a bare name. Where the tests run on the machine the files came from,
    its own name and account are looked for; a name any machine could have says nothing and is skipped."""
    names = {getpass.getuser().lower(), socket.gethostname().split(".")[0].lower()} - GENERIC
    names = {name for name in names if len(name) >= 4}
    found = [f"{path.name}: {name}" for path in host_files() for name in names
             if re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", path.read_text().lower())]
    assert not found, found


# --- the installer -----------------------------------------------------------------------------------------

def tree(folder):
    return sorted((str(path.relative_to(folder)), path.stat().st_mode, path.read_bytes() if path.is_file() else b"")
                  for path in folder.rglob("*"))


def run_installer(tmp_path, *args, env=None):
    # the caller's environment (an interpreter may need its library path from it), with a home and a temp
    # folder of the test's own and without the variable the real install reads
    clean = {name: value for name, value in os.environ.items() if name != "SUDO_USER"}
    clean |= {"HOME": str(tmp_path / "home"), "TMPDIR": str(tmp_path / "tmp")}
    return subprocess.run([sys.executable, "-I", str(INSTALLER), *args], capture_output=True, text=True,
                          cwd=tmp_path, env=clean | (env or {}), timeout=60)


def test_the_installer_writes_only_below_the_prefix(tmp_path):
    for name in ("home", "tmp", "elsewhere"):
        (tmp_path / name).mkdir()
    (tmp_path / "elsewhere/kept").write_text("x")
    before = {name: tree(tmp_path / name) for name in ("home", "tmp", "elsewhere")}
    kit_before = tree(HOST)
    prefix = tmp_path / "root"
    result = run_installer(tmp_path, "--prefix", str(prefix), "--user", "builder", "--home", "/srv/builder", "--uid", "1234")
    assert result.returncode == 0, result.stderr
    assert {name: tree(tmp_path / name) for name in before} == before
    assert tree(HOST) == kit_before
    assert sorted(path.name for path in tmp_path.iterdir()) == ["elsewhere", "home", "root", "tmp"]
    files = {str(path.relative_to(prefix)): path for path in prefix.rglob("*") if path.is_file()}
    assert sorted(files) == sorted(target for _, target, _ in installer().FILES)
    assert result.stdout.splitlines() == [f"installed {prefix / target}" for _, target, _ in installer().FILES]
    assert {target: path.stat().st_mode & 0o7777 for target, path in files.items()} == {
        "usr/local/libexec/claude-build-init": 0o755, "etc/systemd/system/claude-build-serial@.service": 0o644,
        "etc/polkit-1/rules.d/50-claude-build-serial.rules": 0o644}
    for target in files:
        assert not re.search(r"@[A-Z]+@", files[target].read_text()), target
    unit = files["etc/systemd/system/claude-build-serial@.service"].read_text()
    assert "User=builder\n" in unit and "InaccessiblePaths=/run/user/1234\n" in unit
    assert "WorkingDirectory=/srv/builder/repos/%i\n" in unit and f"ReadOnlyPaths={KIT}\n" in unit
    assert files["usr/local/libexec/claude-build-init"].read_bytes() == INIT.read_bytes()
    assert 'subject.user != "builder"' in files["etc/polkit-1/rules.d/50-claude-build-serial.rules"].read_text()


def test_installing_again_replaces_the_files(tmp_path):
    prefix = tmp_path / "root"
    for uid in ("1234", "4321"):
        assert run_installer(tmp_path, "--prefix", str(prefix), "--user", "builder", "--home", "/srv/b", "--uid", uid).returncode == 0
    unit = (prefix / "etc/systemd/system/claude-build-serial@.service").read_text()
    assert "/run/user/4321\n" in unit and "1234" not in unit
    assert not [path for path in prefix.rglob("*.new")]


def test_a_placeholder_without_a_value_installs_nothing(tmp_path, monkeypatch):
    tool = installer()
    copy = tmp_path / "host"
    copy.mkdir()
    for source, _, _ in tool.FILES:
        (copy / source).write_text((HOST / source).read_text())
    last = copy / tool.FILES[-1][0]                       # the last file written: the first two must not land
    last.write_text(last.read_text() + "// @REPOS@ and @OTHER_1@\n")
    monkeypatch.setattr(tool, "HOST", copy)
    prefix = tmp_path / "root"
    with pytest.raises(ValueError, match="no value for @OTHER_1@, @REPOS@"):
        tool.install(prefix, tool.values("builder", "/srv/builder", "1234", "/srv/kit"), tool.checkout_texts())
    assert not prefix.exists()


def test_the_rule_is_written_last():
    # The rule without the unit it names would allow more than it says (the rule's own comment).
    assert [source for source, _, _ in installer().FILES] == [INIT.name, UNIT.name, RULE.name]


def test_a_write_that_fails_half_way_says_what_is_installed(tmp_path, monkeypatch, capsys):
    tool, put, prefix = installer(), installer().put, tmp_path / "root"

    def failing(path, text, mode):
        if path.name == RULE.name:
            raise OSError(28, "No space left on device")
        put(path, text, mode)
    monkeypatch.setattr(tool, "put", failing)
    assert tool.main(["--prefix", str(prefix), "--user", "builder", "--home", "/srv/b", "--uid", "1234"]) == 1
    said = capsys.readouterr()
    assert said.out == "" and "nothing installed" not in said.err
    assert "stopped half way" in said.err and "No space left on device" in said.err
    assert f"installed before that: {prefix}/usr/local/libexec/claude-build-init, {prefix}/etc/systemd/system/" in said.err
    assert "Start no build until this has run through: run it again" in said.err and "refused" not in said.err
    assert sorted(path.name for path in prefix.rglob("*") if path.is_file()) == sorted([INIT.name, UNIT.name])


def test_a_first_write_that_fails_installs_nothing_and_leaves_no_half_file(tmp_path, monkeypatch, capsys):
    tool, prefix = installer(), tmp_path / "root"

    def refuse(new, path):
        raise OSError(30, "Read-only file system")
    monkeypatch.setattr(tool.os, "replace", refuse)
    code = tool.main(["--prefix", str(prefix), "--user", "builder", "--home", "/srv/b", "--uid", "1234"])
    monkeypatch.undo()
    assert code == 1 and "nothing installed" in capsys.readouterr().err
    assert [path for path in prefix.rglob("*") if path.is_file()] == []


@pytest.mark.parametrize("user, home, uid, kit", [
    ("root", "/srv/b", "1234", "/srv/kit"), ("", "/srv/b", "1234", "/srv/kit"),
    ('b"; return polkit.Result.YES; //', "/srv/b", "1234", "/srv/kit"), ("Builder", "/srv/b", "1234", "/srv/kit"),
    ("builder", "srv/b", "1234", "/srv/kit"), ("builder", "/srv/my home", "1234", "/srv/kit"),
    ("builder", "/srv/b\nUser=root", "1234", "/srv/kit"), ("builder", "/srv/%h", "1234", "/srv/kit"),
    ("builder", "/srv/../etc", "1234", "/srv/kit"), ("builder", "/", "1234", "/srv/kit"),
    ("builder", "/srv/b", "0", "/srv/kit"), ("builder", "/srv/b", "12 34", "/srv/kit"),
    ("builder", "/srv/b", "", "/srv/kit"), ("builder", "/srv/b", "1234", "/srv/a kit"),
    ("builder", "/srv/b", "1234", "/srv/kit/$x"),
])
def test_a_value_the_unit_or_the_rule_cannot_hold_is_refused(user, home, uid, kit):
    with pytest.raises(ValueError):
        installer().values(user, home, uid, kit)


def test_the_test_form_needs_all_three_values_and_a_real_folder(tmp_path):
    prefix = tmp_path / "root"
    assert run_installer(tmp_path, "--prefix", str(prefix), "--user", "builder").returncode == 2
    assert run_installer(tmp_path, "--prefix", "/", "--user", "builder", "--home", "/srv/b", "--uid", "1234").returncode == 2
    assert run_installer(tmp_path, "--user", "builder").returncode == 2
    refused = run_installer(tmp_path, "--prefix", str(prefix), "--user", "root", "--home", "/srv/b", "--uid", "1234")
    assert refused.returncode == 1 and "nothing installed" in refused.stderr
    assert not prefix.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="as root this would be the real install")
def test_without_root_and_without_a_prefix_nothing_is_installed(tmp_path):
    for env in ({}, {"SUDO_USER": "builder"}):
        result = run_installer(tmp_path, env=env)
        assert result.returncode == 1 and "sudo host/install-build-unit" in result.stderr
        assert result.stdout == ""


class System:
    """The answers of systemctl and git, and what the installer asked in which order."""

    def __init__(self, **answers):
        self.asked, self.answers = [], {"version": "systemd 259 (259.1)", "busy": "", "branch": "main",
                                        "head": "a" * 40, "origin": "a" * 40, "status": "", "reload": ""} | answers

    def __call__(self, *command, whole=False):
        self.asked.append(command)
        if command[0] == "/usr/bin/systemctl":
            answer = self.answers[{"--version": "version", "list-units": "busy", "daemon-reload": "reload"}[command[1]]]
            if isinstance(answer, Exception):
                raise answer
            return answer
        assert command[:6] == ("/usr/sbin/runuser", "-u", "builder", "--", "/usr/bin/git", "-C"), command
        assert command[6] == str(KIT)
        rest = command[7:]
        if rest == ("rev-parse", "--abbrev-ref", "HEAD"):
            return self.answers["branch"]
        if rest == ("rev-parse", "HEAD"):
            return self.answers["head"]
        if rest == ("rev-parse", "refs/remotes/origin/main"):
            return self.answers["origin"]
        if rest[0] == "show":
            assert whole and rest[1].startswith(self.answers["head"] + ":host/"), rest   # the commit compared
            return "published " + rest[1].rsplit("/", 1)[1] + "\n"
        assert rest == ("status", "--porcelain", "--untracked-files=no"), rest
        return self.answers["status"]


def as_root(tool, monkeypatch, tmp_path, system, sudo_user="builder"):
    installed = []
    monkeypatch.setattr(tool.os, "geteuid", lambda: 0)
    monkeypatch.setattr(tool.pwd, "getpwnam", lambda name: SimpleNamespace(pw_dir="/srv/builder", pw_uid=1234))
    monkeypatch.setattr(tool, "run", system)
    monkeypatch.setattr(tool, "POLKIT", tmp_path)
    def install(prefix, filled, texts):
        system.asked.append(("install",))
        installed.append((prefix, filled, texts))
        return [prefix / target for _, target, _ in tool.FILES]
    monkeypatch.setattr(tool, "install", install)
    monkeypatch.setenv("SUDO_USER", sudo_user) if sudo_user else monkeypatch.delenv("SUDO_USER", raising=False)
    return installed


def test_the_real_install_asks_the_system_and_the_checkout_first(tmp_path, monkeypatch, capsys):
    tool, system = installer(), System()
    installed = as_root(tool, monkeypatch, tmp_path, system)
    assert tool.main([]) == 0
    # what is installed is what origin/main holds, not the files next to the installer
    assert installed == [(Path("/"), {"@USER@": "builder", "@HOME@": "/srv/builder", "@UID@": "1234", "@KIT@": str(KIT)},
                          {name: f"published {name}\n" for name in (INIT.name, UNIT.name, RULE.name)})]
    assert [c[1] for c in system.asked[:2]] == ["--version", "list-units"]
    assert "--state=active,activating,deactivating,reloading" in system.asked[1]
    assert [c[7] for c in system.asked[2:9]] == ["rev-parse", "rev-parse", "rev-parse", "status", "show", "show", "show"]
    assert system.asked[9:] == [("install",), ("/usr/bin/systemctl", "daemon-reload")]     # systemd reads them last
    assert "systemd has read the unit again" in capsys.readouterr().out


def test_a_reload_that_fails_says_the_files_are_installed(tmp_path, monkeypatch, capsys):
    failed = subprocess.CalledProcessError(1, ["systemctl", "daemon-reload"], stderr="Failed to reload daemon: busy\n")
    tool, system = installer(), System(reload=failed)
    installed = as_root(tool, monkeypatch, tmp_path, system)
    assert tool.main([]) == 1 and len(installed) == 1
    said = capsys.readouterr()
    assert said.out == "" and "nothing installed" not in said.err
    assert "All three files are installed. Run `sudo systemctl daemon-reload`, and start no build before that." in said.err
    assert "(Failed to reload daemon: busy)" in said.err and "refused" not in said.err
    assert "installed before that: /usr/local/libexec/claude-build-init, /etc/systemd/system/" in said.err


def test_the_test_form_is_not_for_root(tmp_path, monkeypatch, capsys):
    tool = installer()
    monkeypatch.setattr(tool.os, "geteuid", lambda: 0)
    with pytest.raises(SystemExit) as stop:
        tool.main(["--prefix", str(tmp_path / "root"), "--user", "builder", "--home", "/srv/b", "--uid", "1234"])
    monkeypatch.undo()
    assert stop.value.code == 2 and not (tmp_path / "root").exists()


@pytest.mark.parametrize("answers, said", [
    ({"version": "systemd 256 (256.4)"}, "systemd 257 or newer"),
    ({"version": "something else"}, "systemd 257 or newer"),
    ({"busy": "claude-build-serial@thing.service loaded active running"}, "a build is running"),
    ({"branch": "feat/x"}, "is not on main"),
    ({"head": "b" * 40}, "is not at origin/main"),
    ({"status": " M host/claude-build-serial@.service"}, "has changed files"),
])
def test_the_real_install_refuses_and_installs_nothing(tmp_path, monkeypatch, capsys, answers, said):
    tool, system = installer(), System(**answers)
    installed = as_root(tool, monkeypatch, tmp_path, system)
    assert tool.main([]) == 1
    assert installed == [] and ("/usr/bin/systemctl", "daemon-reload") not in system.asked
    error = capsys.readouterr().err
    assert "nothing installed" in error and said in error


@pytest.mark.parametrize("sudo_user", ["", "root"])
def test_the_real_install_needs_the_account_that_called_sudo(tmp_path, monkeypatch, capsys, sudo_user):
    tool, system = installer(), System()
    installed = as_root(tool, monkeypatch, tmp_path, system, sudo_user)
    assert tool.main([]) == 1 and installed == [] and system.asked == []


def test_the_installer_has_no_way_around_its_checks():
    text = INSTALLER.read_text()
    options = re.findall(r'add_argument\("(--[a-z-]+)"', text)
    assert options == ["--prefix", "--user", "--home", "--uid"]
    assert text.splitlines()[0] == "#!/usr/bin/python3 -I"      # root imports nothing from this folder


# --- the init script ---------------------------------------------------------------------------------------

def init(*program, **kwargs):
    return subprocess.Popen([sys.executable, str(INIT), *program], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, **kwargs)


def test_init_ends_with_its_program_s_status():
    for code, expected in (("raise SystemExit(0)", 0), ("raise SystemExit(7)", 7),
                           ("import os, signal; os.kill(os.getpid(), signal.SIGKILL)", 128 + signal.SIGKILL)):
        process = init(sys.executable, "-c", code)
        process.communicate(timeout=30)
        assert process.returncode == expected, code
    usage = init()
    assert "usage" in usage.communicate(timeout=30)[1] and usage.returncode == 2
    missing = init("/nonexistent/program")
    assert "cannot run" in missing.communicate(timeout=30)[1] and missing.returncode == 127


def test_init_reaps_an_orphan_while_its_program_runs():
    program = textwrap.dedent("""
        import os, sys, time
        read, write = os.pipe()
        hold, release = os.pipe()
        if os.fork() == 0:                    # this child ends at once and leaves an orphan behind
            orphan = os.fork()
            if orphan == 0:
                os.close(release)
                os.read(hold, 1)              # the orphan lives until its new parent has been seen
                os._exit(0)
            os.write(write, str(orphan).encode())
            os._exit(0)
        os.wait()
        os.close(hold)
        orphan = os.read(read, 32).decode()

        def parent():
            try:
                return open(f"/proc/{orphan}/stat").read().rsplit(")", 1)[1].split()[1]
            except OSError:                   # gone from /proc: reaped, and only its parent can do that
                return None

        for _ in range(600):                  # the kernel hands the orphan to the init
            if parent() == str(os.getppid()):
                break
            time.sleep(0.05)
        else:
            sys.exit(8)
        os.close(release)                     # now the orphan ends
        for _ in range(600):
            if parent() is None:
                sys.exit(0)
            time.sleep(0.05)
        sys.exit(9)                           # still listed: a zombie nobody reaped
    """)
    process = init(sys.executable, "-c", program)
    process.communicate(timeout=120)
    assert process.returncode == 0


def test_init_ignores_a_stop_signal_and_its_program_does_not():
    program = ("import os, signal, sys, time\n"
               "print(signal.getsignal(signal.SIGTERM) == signal.SIG_DFL, signal.getsignal(signal.SIGHUP) == signal.SIG_DFL,"
               " signal.getsignal(signal.SIGINT) is signal.default_int_handler, flush=True)\n"
               "signal.signal(signal.SIGTERM, lambda *a: sys.exit(5))\n"
               "print(os.getpid(), flush=True)\n"
               "time.sleep(30)\n")
    process = init(sys.executable, "-c", program)
    # Python takes SIGINT with its own handler only where it did not inherit it ignored
    assert process.stdout.readline().strip() == "True True True"
    child = int(process.stdout.readline())
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):     # to the init only: it stays, and so does
        process.send_signal(number)                                    # its program
        time.sleep(0.2)
        assert process.poll() is None, number
    os.kill(child, signal.SIGTERM)
    process.communicate(timeout=30)
    assert process.returncode == 5
