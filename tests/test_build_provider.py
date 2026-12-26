"""Claude Code and Codex as providers of the serial loop (templates/scripts/build_provider.py): who
implements, who reviews, what a Codex session is given and how its output is read. The loop tests run
tests/fakes/codex, which refuses to play unless it was started the way build_provider.py says."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

from harness import KIT, Harness
from test_build_serial import _fakes_executable, approve, prs_of, run_loop, summaries  # noqa: F401 — the fixture applies here too


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, KIT / "templates/scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_from(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


provider, homes, owner_list = load("build_provider"), load("build_home"), load("build_isolation").owner_list
AUTHORS = ".local/state/claude-build/repo/authors.json"
LOGIN = {"auth_mode": "chatgpt", "OPENAI_API_KEY": "sk-billed-per-use", "last_refresh": "2026-12-25",
         "tokens": {"access_token": "codex-login"}}


def starts(h: Harness, role: str) -> list[str]:
    """The provider of every session of `role`, in order."""
    return [e.get("provider", "claude") for e in h.events() if e["event"] == "start" and e["role"] == role]


# ---- who runs a role

def test_a_pull_request_is_reviewed_by_the_provider_that_did_not_write_it() -> None:
    assert provider.reviewer({}, "claude") == "codex" and provider.reviewer({}, "codex") == "claude"
    assert provider.reviewer({"reviewer_provider": "other"}, "codex") == "claude"
    assert provider.reviewer({"reviewer_provider": "claude"}, "claude") == "claude"      # the owner's own choice
    assert provider.worker({}, {}) == "claude" and provider.worker({"worker_provider": "codex"}, {}) == "codex"
    assert provider.worker({"worker_provider": "claude"}, {"BUILD_WORKER": "codex"}) == "codex"   # this start's
    for call in (lambda: provider.worker({"worker_provider": "gemini"}, {}),
                 lambda: provider.worker({}, {"BUILD_WORKER": "both"}),
                 lambda: provider.reviewer({"reviewer_provider": "same"}, "claude")):
        with pytest.raises(ValueError):
            call()


def test_the_providers_a_run_needs_include_the_reviewer_of_work_an_earlier_run_began() -> None:
    assert provider.needed({"reviewer_provider": "claude"}, {}) == {"claude"}
    assert provider.needed({}, {}) == {"claude", "codex"}
    assert provider.needed({"reviewer_provider": "codex"}, {"BUILD_WORKER": "codex"}) == {"codex"}
    assert provider.needed({"reviewer_provider": "codex", "advisor_model": "x"}, {"BUILD_WORKER": "codex"}) == {"claude", "codex"}
    assert provider.needed({"reviewer_provider": "claude"}, {}, {"codex"}) == {"claude", "codex"}


@pytest.mark.parametrize("case", ["ok", "no login", "key only", "not listed", "others can write the list",
                                  "list is a link", "no model"])
def test_a_codex_role_needs_a_subscription_login_and_the_owners_word(tmp_path: Path, case: str) -> None:
    config = {"codex_model": "" if case == "no model" else "gpt-x"}
    (tmp_path / ".codex").mkdir()
    if case != "no login":
        login = {"auth_mode": "apikey", "OPENAI_API_KEY": "sk-billed-per-use"} if case == "key only" else LOGIN
        (tmp_path / ".codex/auth.json").write_text(json.dumps(login))
    consent = tmp_path / provider.CONSENT
    consent.parent.mkdir(parents=True)
    names = "# may start Codex\nother\n" if case == "not listed" else "other\napp   # the pilot\n"
    if case == "list is a link":
        (tmp_path / "elsewhere").write_text(names)
        consent.symlink_to(tmp_path / "elsewhere")
    else:
        consent.write_text(names)
        consent.chmod(0o666 if case == "others can write the list" else 0o600)
    said = provider.problem(config, {}, tmp_path, "app", owner_list)
    assert provider.problem({"reviewer_provider": "claude"}, {}, tmp_path, "app", owner_list) == ""   # no Codex role: nothing to ask
    if case == "ok":
        assert said == ""
    elif case == "no model":
        assert "codex_model is empty" in said
    elif case in ("no login", "key only"):
        assert "not signed in with a subscription" in said and "billed per use" in said
    elif case == "not listed":
        assert f"`app` is not in ~/{provider.CONSENT}" in said and "sandbox" in said and "reviewer_provider: claude" in said
    else:                                         # the owner listed it in a file that does not count: say that
        assert f"~/{provider.CONSENT} does not count" in said and "is not in" not in said
        assert ("chmod 600" if case == "others can write the list" else "it is a link") in said


def test_the_way_out_by_the_build_block_is_not_named_for_an_issue_codex_began(tmp_path: Path) -> None:
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex/auth.json").write_text(json.dumps(LOGIN))
    config = {"reviewer_provider": "claude", "codex_model": "gpt-x"}
    assert provider.problem(config, {}, tmp_path, "app", owner_list) == ""
    said = provider.problem(config, {}, tmp_path, "app", owner_list, {"codex"})
    assert "`app` is not in ~/.config/claude-build/codex-sessions" in said and "reviewer_provider" not in said
    assert "reviewer_provider: claude" in provider.problem({"codex_model": "gpt-x"}, {}, tmp_path, "app", owner_list)


def test_a_wrong_provider_name_is_a_reason_not_a_crash(tmp_path: Path) -> None:
    assert "it is claude or codex" in provider.problem({"worker_provider": "gemini"}, {}, tmp_path, "app", owner_list)


# ---- what a Codex session is started with

def test_a_slash_command_becomes_the_task_of_a_codex_session() -> None:
    text = provider.prompt("/issue 7 --orchestrated\nRetry: the checks were red.")
    assert "`/issue 7 --orchestrated`" in text and ".claude/skills/issue/SKILL.md" in text and "CLAUDE.md" in text
    assert text.endswith("Retry: the checks were red.") and "`7 --orchestrated`" in text
    review = provider.prompt("/review 12", "Post exactly one review. <!-- build-review: ab12 -->")
    assert "`/review 12`" in review and ".claude/skills/review/SKILL.md" in review
    assert review.endswith("<!-- build-review: ab12 -->")
    assert "a call they refuse is not yours to make another way" in review
    for other in ("do something else", "/ship 1", "/issue"):
        with pytest.raises(ValueError):
            provider.prompt(other)


def test_codex_starts_without_the_owners_settings_and_with_its_own_sandbox_off() -> None:
    argv = provider.command("the task", "gpt-x", Path("/work"))
    assert argv[:3] == ["codex", "exec", "--json"] and argv[-1] == "the task"
    assert "--ignore-user-config" in argv and provider.UNSANDBOXED in argv
    # the session's commands get the environment the loop built: Codex's own filter would drop names with KEY in
    # them, and with that the key of the build's GitHub filter
    assert [argv[i + 1] for i, arg in enumerate(argv) if arg == "-c"] == [
        "shell_environment_policy.inherit=all", "shell_environment_policy.ignore_default_excludes=true"]
    assert argv[argv.index("--model") + 1] == "gpt-x" and argv[argv.index("-C") + 1] == "/work"


def test_a_codex_session_gets_a_copy_of_the_subscription_login_and_never_the_billed_key(tmp_path: Path) -> None:
    owner = tmp_path / "owner"
    (owner / ".codex/packages").mkdir(parents=True)
    (owner / ".codex/auth.json").write_text(json.dumps(LOGIN))
    (owner / ".codex/config.toml").write_text("model = 'the owner's'\n")
    (owner / ".codex/history.jsonl").write_text("{}\n")
    with homes.Home(tmp_path / "homes", owner, homes.CODEX, interval=0.05) as home:
        assert home.env() == {"CODEX_HOME": str(home.path)}
        assert sorted(p.name for p in home.path.iterdir()) == ["auth.json", "packages"]
        assert json.loads((home.path / "auth.json").read_text()) == {k: v for k, v in LOGIN.items() if k != "OPENAI_API_KEY"}
        assert home.rows() == [(str(home.path), "rw"), (str(owner / ".codex/packages"), "ro")]
        renewed = {"auth_mode": "apikey", "last_refresh": "now", "tokens": {"access_token": "renewed"},
                   "OPENAI_API_KEY": "sk-planted"}
        (home.path / "auth.json.new").write_text(json.dumps(renewed))
        os.replace(home.path / "auth.json.new", home.path / "auth.json")
    kept = json.loads((owner / ".codex/auth.json").read_text())
    assert kept["tokens"] == {"access_token": "renewed"} and kept["last_refresh"] == "now"
    assert kept["OPENAI_API_KEY"] == "sk-billed-per-use"            # the owner's stays, a session's never arrives
    assert kept["auth_mode"] == "chatgpt"       # how the owner's Codex signs in is not a session's to set: next to
    assert not home.path.exists()               # the key above, `apikey` would make it bill per use


def test_a_session_that_only_changes_how_the_owner_signs_in_changes_nothing_of_the_owners(tmp_path: Path) -> None:
    owner = tmp_path / "owner"
    (owner / ".codex").mkdir(parents=True)
    (owner / ".codex/auth.json").write_text(json.dumps(LOGIN))
    with homes.Home(tmp_path / "homes", owner, homes.CODEX, interval=0.05) as home:
        (home.path / "auth.json").write_text(json.dumps({"auth_mode": "apikey", "tokens": LOGIN["tokens"]}))
    assert json.loads((owner / ".codex/auth.json").read_text()) == LOGIN


# ---- reading `codex exec --json`

def events(*rows) -> str:
    return "\n".join(row if isinstance(row, str) else json.dumps(row) for row in rows)


START = ({"type": "thread.started", "thread_id": "0199aaaa-0000-7000-8000-000000000001"}, {"type": "turn.started"})
ANSWER = {"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "**Approved.**"}}
ACTION = {"type": "item.completed", "item": {"id": "i1", "type": "command_execution", "command": "pytest -q"}}
DONE = {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}}


def test_an_answer_counts_only_when_the_one_turn_completed_after_it() -> None:
    good = provider.Stream(events(*START, ACTION, ANSWER, DONE))
    assert good.completed and good.acted and good.thread.endswith("0001")
    assert good.results == [{"type": "result", "subtype": "success", "is_error": False, "result": "**Approved.**"}]
    assert good.diagnostics(0, 30, str)[:2] == ("", "")
    for raw in (events(*START, ANSWER),                                             # the turn never completed
                events(*START, ANSWER, {"type": "turn.failed", "error": {"message": "stream closed"}}),
                events(*START, ANSWER, DONE, {"type": "turn.started"}, DONE),     # a second turn without an answer
                events(*START, ANSWER, {"type": "mystery"}, DONE),                # something this does not know
                events(*START, ANSWER, DONE, "{not json"),
                events(*START, {"type": "item.completed", "item": {"id": "i", "type": ["agent_message"]}}, ANSWER, DONE)):
        stream = provider.Stream(raw)
        assert not stream.results, raw
        assert stream.diagnostics(0, 30, str)[0], raw


def test_an_item_of_a_kind_this_does_not_know_is_work_the_session_did_and_never_an_answer() -> None:
    """Codex names new kinds of work from one version to the next. One of them must not end every session
    as unreadable, must not count as the answer, and must not make a usage limit look like a session that
    did nothing."""
    new = {"type": "item.completed", "item": {"id": "i", "type": "new_kind", "text": "**Approved.**"}}
    stream = provider.Stream(events(*START, new, DONE))
    assert stream.completed and stream.acted and not stream.results
    stream = provider.Stream(events(*START, new, ANSWER, DONE))
    assert [r["result"] for r in stream.results] == ["**Approved.**"] and "$ new_kind" in stream.text
    limit = {"type": "turn.failed", "error": {"message": "You've hit your usage limit. Try again at 3:14 PM."}}
    assert provider.Stream(events(*START, new, limit)).diagnostics(1, 30, str)[1] == ""


def test_a_reconnect_notice_before_the_end_of_the_turn_is_not_a_failure() -> None:
    stream = provider.Stream(events(*START, {"type": "error", "message": "Reconnecting... 1/5"}, ANSWER, DONE))
    assert stream.completed and stream.results and stream.diagnostics(0, 30, str)[0] == ""


def test_a_usage_limit_is_a_wait_only_when_the_session_did_nothing() -> None:
    limit = {"type": "turn.failed", "error": {"message": "You've hit your usage limit. Try again at 3:14 PM."}}
    idle = provider.Stream(events(*START, limit)).diagnostics(1, 30, str)
    assert idle[0] and "usage limit" in idle[1]
    acted = provider.Stream(events(*START, ACTION, limit)).diagnostics(1, 30, str)
    assert acted[0] and acted[1] == ""                               # half-done work is a failure, not a wait
    assert provider.Stream(events(*START, limit)).diagnostics(None, 30, str)[:2] == ("timed out after 30 min", "")
    plain = provider.Stream("error: unexpected argument\n").diagnostics(2, 30, str)
    assert plain[0].startswith("exited with 2") and plain[1] == ""


def test_a_line_separator_inside_a_string_does_not_cut_an_event_in_two() -> None:
    """JSON allows U+2028 and U+0085 unescaped in a string; splitlines() would split the event there and the
    session's review would be thrown away."""
    for mark in ("\u2028", "\u0085", "\x0c"):
        noisy = json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "command_execution", "command": "cat",
                                                              "aggregated_output": f"a{mark}b"}}, ensure_ascii=False)
        stream = provider.Stream("\n".join([events(*START).rstrip("\n"), noisy, events(ANSWER, DONE)]))
        assert stream.completed and not stream.invalid and stream.results[0]["result"] == "**Approved.**", repr(mark)


def test_a_tool_call_in_the_record_makes_a_usage_limit_a_failure(tmp_path: Path) -> None:
    """The wiring the record reader is there for: Codex printed no event for the command, so only the record
    says the session worked before it met the limit."""
    sessions = load("build_session")
    thread, raw = START[0]["thread_id"], events(*START, {"type": "turn.failed", "error": {
        "message": "You've hit your usage limit. Try again at 3:14 PM."}})
    record = tmp_path / "sessions/2026/12/25" / f"rollout-2026-12-25T10-00-00-{thread}.jsonl"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"type": "turn_context", "payload": {"model": "gpt-x"}}) + "\n")
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        folder = type("Folder", (), {"fd": fd})()
        idle = sessions.stream(None, "codex", raw, folder)
        assert idle.models == {"gpt-x"} and "usage limit" in idle.diagnostics(1, 30, str)[1]
        with record.open("a") as out:
            out.write(json.dumps({"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec"}}) + "\n")
        worked = sessions.stream(None, "codex", raw, folder)
        assert worked.acted and worked.diagnostics(1, 30, str)[1] == "" and worked.diagnostics(1, 30, str)[0]
    finally:
        os.close(fd)


def test_the_record_reader_stops_at_a_total_it_reads_and_opens(tmp_path: Path, monkeypatch) -> None:
    """A session writes its own record folder: many large files or many folders must not hold the loop."""
    thread = "0199aaaa-0000-7000-8000-000000000001"
    day = tmp_path / "sessions/2026/12/25"
    day.mkdir(parents=True)
    first = day / f"rollout-00-{thread}.jsonl"
    with first.open("w") as out:
        out.write(json.dumps({"type": "turn_context", "payload": {"model": "gpt-x"}}) + "\n")
        out.truncate(1 << 22)
    for i in range(1, 16):
        os.link(first, day / f"rollout-{i:02d}-{thread}.jsonl")
    read, real = [], os.read
    monkeypatch.setattr(provider.os, "read", lambda fd, size: (read.append(real(fd, size)), read[-1])[1])
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert provider.record(fd, thread) == ({"gpt-x"}, True)  # cut short: not a session that did nothing
        assert sum(map(len, read)) <= provider.RECORD_BYTES < 16 * (1 << 22)
        monkeypatch.setattr(provider, "RECORD_ENTRIES", 3)       # sessions/<year>/<month>/<day>/<file> is four
        assert provider.record(fd, thread) == (set(), True)      # cut short: not a session that did nothing
    finally:
        os.close(fd)


def test_only_a_record_read_in_full_says_a_session_did_nothing(tmp_path: Path) -> None:
    """Whatever the loop could not read makes the session one that acted: a usage limit is then a failure,
    not a wait that repeats half-done work."""
    thread = "0199aaaa-0000-7000-8000-000000000001"
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    call = json.dumps({"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec"}}) + "\n"
    try:
        assert provider.record(fd, thread) == (set(), False)            # Codex ended before it wrote anything
        day = tmp_path / "sessions/2026/12/25"
        day.mkdir(parents=True)
        (tmp_path / "sessions/2026/notes.txt").write_text("a plain file among the folders")
        record = day / f"rollout-a-{thread}.jsonl"
        record.write_text(json.dumps({"type": "turn_context", "payload": {"model": "gpt-x"}}) + "\n")
        assert provider.record(fd, thread) == ({"gpt-x"}, False)
        with record.open("a") as out:                                   # one file longer than the loop reads of it,
            out.write(json.dumps({"type": "event_msg", "payload": {"pad": "x" * (5 << 20)}}) + "\n" + call)   # the call last
        assert provider.record(fd, thread) == ({"gpt-x"}, True)
        record.write_text(json.dumps({"type": "turn_context", "payload": {"model": "gpt-x"}}) + "\n")
        for closed in (record, day, tmp_path / "sessions"):
            closed.chmod(0)
            try:
                assert provider.record(fd, thread) == (set(), True), closed
            finally:
                closed.chmod(0o700)
        assert provider.record(fd, thread) == ({"gpt-x"}, False)
        for put in (lambda: record.mkdir(), lambda: os.mkfifo(record)):  # something else under the record's name
            kept = record.read_bytes()
            record.unlink()
            put()
            try:
                assert provider.record(fd, thread) == (set(), True)
            finally:
                record.rmdir() if record.is_dir() else record.unlink()
                record.write_bytes(kept)
        assert provider.record(fd, thread) == ({"gpt-x"}, False)
        for i in range(70):                                             # 71 days: the oldest are not looked at
            (tmp_path / "sessions/2026/12" / f"{i + 26:02d}").mkdir()
        assert provider.record(fd, thread) == (set(), True)
    finally:
        os.close(fd)


def test_the_record_reader_takes_the_newest_first_and_a_folder_too_full_counts_as_work(tmp_path: Path, monkeypatch) -> None:
    thread = "0199aaaa-0000-7000-8000-000000000001"
    for day, model in (("24", "gpt-old"), ("25", "gpt-new")):
        folder = tmp_path / "sessions/2026/12" / day
        folder.mkdir(parents=True)
        (folder / f"rollout-a-{thread}.jsonl").write_text(json.dumps({"type": "turn_context", "payload": {"model": model}}) + "\n")
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert provider.record(fd, thread) == ({"gpt-old", "gpt-new"}, False)
        monkeypatch.setattr(provider, "RECORD_BYTES", 60)        # enough for one of the two
        assert provider.record(fd, thread) == ({"gpt-new"}, True)
        monkeypatch.undo()
        for i in range(64):                                      # 65 names in the newest day's folder
            (tmp_path / "sessions/2026/12/25" / f"note-{i:02d}").write_text("")
        assert provider.record(fd, thread) == ({"gpt-old", "gpt-new"}, True)
    finally:
        os.close(fd)


def test_the_model_and_a_tool_call_are_read_from_the_sessions_record_without_following_a_link(tmp_path: Path) -> None:
    """The shapes are those of a record Codex 0.169.0 wrote: it printed no event for the command it ran
    through its script tool, and the record held the call."""
    thread = "0199aaaa-0000-7000-8000-000000000001"
    home, outside = tmp_path / "home", tmp_path / "outside"
    record = home / "sessions/2026/12/25" / f"rollout-2026-12-25T10-00-00-{thread}.jsonl"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"type": "turn_context", "payload": {"model": "gpt-x"}}) + "\n" +
                      json.dumps({"type": "turn_context", "payload": {"model": "not a model name!"}}) + "\nnot json\n")
    (record.parent / "rollout-other-thread.jsonl").write_text(
        json.dumps({"type": "turn_context", "payload": {"model": "gpt-y"}}) + "\n" +
        json.dumps({"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec"}}))
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert provider.record(fd, thread) == ({"gpt-x"}, False)
        with record.open("a") as out:
            out.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant"}}) + "\n" +
                      json.dumps({"type": "event_msg", "payload": {"type": "token_count"}}) + "\n")
        assert provider.record(fd, thread) == ({"gpt-x"}, False)
        with record.open("a") as out:
            out.write(json.dumps({"type": "response_item", "payload": {
                "type": "custom_tool_call", "status": "completed", "name": "exec",
                "input": 'await tools.exec_command({cmd:"cat note.txt"})'}}) + "\n")
        assert provider.record(fd, thread) == ({"gpt-x"}, True)
        assert provider.record(fd, "../../etc") == (set(), False) and provider.record(None, thread) == (set(), False)
        # the record replaced by a link, then its folder: neither is followed
        (outside / "2026/12/25").mkdir(parents=True)
        (outside / "2026/12/25" / record.name).write_text(json.dumps({"type": "turn_context", "payload": {"model": "leaked"}}))
        record.unlink()
        record.symlink_to(outside / "2026/12/25" / record.name)
        assert provider.record(fd, thread) == (set(), True)        # not read, and not a session that did nothing
        os.rename(home / "sessions", home / "was")
        (home / "sessions").symlink_to(outside)
        assert provider.record(fd, thread) == (set(), True)
    finally:
        os.close(fd)


# ---- in the loop

@pytest.mark.parametrize("worker", ["claude", "codex"])
def test_each_provider_builds_and_the_other_one_reviews(tmp_path: Path, monkeypatch, worker: str) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.codex()
    monkeypatch.setenv("BUILD_WORKER", worker)
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other"})[0] == 0
    assert prs_of(h, 1)[0]["state"] == "MERGED"
    reviewer = provider.other(worker)
    assert starts(h, "worker") == [worker] and starts(h, "reviewer") == [reviewer]
    assert not (tmp_path / AUTHORS).exists() or json.loads((tmp_path / AUTHORS).read_text()) == {}   # merged: forgotten
    models = {e.get("provider", "claude"): e["model"] for e in h.events() if e["event"] == "start"}
    assert models["codex"] == h.mod.CONFIG["codex_model"] and models["claude"] != models["codex"]
    [summary] = summaries(h)
    assert "| Built by | Reviewed by |" in summary
    row = next(line for line in summary.splitlines() if line.startswith("| #1 "))
    built, reviewed = [cell.strip() for cell in row.split("|")[-3:-1]]
    assert built.startswith(worker + " ") and reviewed.startswith(reviewer + " ")
    assert f"codex {models['codex']}" in row
    assert not list((h.repo / ".build/home").glob("*"))             # no provider folder is left


def test_a_sent_back_pull_request_goes_to_its_author_and_then_to_the_other_provider_again(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.codex()
    h.scenario_data = {"reviewer": {"1": ["reject", "merge"]}}
    monkeypatch.setenv("BUILD_WORKER", "codex")
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other"})[0] == 0
    assert prs_of(h, 1)[0]["state"] == "MERGED"
    assert starts(h, "worker") == ["codex", "codex"] and starts(h, "reviewer") == ["claude", "claude"]


def test_an_issue_stays_with_the_provider_that_began_it(tmp_path: Path, monkeypatch) -> None:
    """A later start with the other worker does not make a pull request with two authors, whose reviewer
    would have written part of it."""
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    h.codex()
    h.scenario_data = {"reviewer": {"1": ["reject", "reject", "reject", "merge"]}}
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other", "serial_review_rounds": 1})[0] == 0
    assert prs_of(h, 1)[0]["state"] == "OPEN" and "blocked" in h.labels(1)
    assert json.loads((tmp_path / AUTHORS).read_text()) == {"1": "claude"}       # issue 2 merged: forgotten
    before = len(h.events())
    from test_build_serial import edit_state

    def ready(state):
        labels = state["issues"]["1"]["labels"]
        labels.remove("blocked")
        labels.append("ready")
    edit_state(h, ready)
    monkeypatch.setenv("BUILD_WORKER", "codex")
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other", "serial_review_rounds": 2})[0] == 0
    later = [e for e in h.events()[before:] if e["event"] == "start" and e["issue"] == 1]
    assert later and {e.get("provider", "claude") for e in later if e["role"] == "worker"} <= {"claude"}
    assert {e.get("provider", "claude") for e in later if e["role"] == "reviewer"} == {"codex"}


def _ready(state):
    labels = state["issues"]["1"]["labels"]
    labels.remove("blocked")
    labels.append("ready")


def _tool(h: Harness, *args: str):
    import subprocess
    import sys
    return subprocess.run([sys.executable, "scripts/build_session.py", *args], cwd=h.repo, env=h.env(),
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("rule", ["other", "claude"])
def test_a_branch_the_build_has_no_record_of_goes_to_no_provider_until_the_owner_says_who_wrote_it(
        tmp_path: Path, monkeypatch, capsys, rule: str) -> None:
    """A branch without a record is not Claude's by default: a routed build uses the same branch names and
    its worker can be Codex, and so can a record be gone. With `other` the build cannot tell which provider
    did not write it. A build block that names its reviewer never asked."""
    from test_build_serial import edit_state
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.codex()
    h.scenario_data = {"reviewer": {"1": ["reject", "reject", "merge"]}}
    assert run_loop(h, monkeypatch, {"reviewer_provider": "claude", "serial_review_rounds": 1})[0] == 0
    assert "blocked" in h.labels(1) and prs_of(h, 1)[0]["state"] == "OPEN"
    (tmp_path / AUTHORS).unlink()                 # as after a routed build or one before this release
    edit_state(h, _ready)
    before = len(h.events())
    monkeypatch.setenv("BUILD_WORKER", "codex")
    assert run_loop(h, monkeypatch, {"reviewer_provider": rule, "serial_review_rounds": 2})[0] == 0
    later = [(e["role"], e.get("provider", "claude")) for e in h.events()[before:] if e["event"] == "start"]
    if rule == "claude":                          # the reviewer is named: who wrote it changes nothing
        assert ("reviewer", "claude") in later and ("reviewer", "codex") not in later
        assert ("worker", "codex") in later       # a second provider may now have written part of it: said
        assert "#1: branch issue-1 has no record of who wrote it; codex continues it" in capsys.readouterr().out
        assert prs_of(h, 1)[0]["state"] == "MERGED" and not (tmp_path / AUTHORS).exists()    # and nothing is recorded
        return
    assert not later and "blocked" in h.labels(1) and prs_of(h, 1)[0]["state"] == "OPEN"
    said = h.comments(1)[-1]
    assert "no record of who wrote it" in said and "python3 scripts/build_session.py wrote 1 claude" in said
    assert _tool(h, "wrote", "1", "gemini").returncode and _tool(h, "wrote", "x", "claude").returncode
    assert (_tool(h, "wrote", "1", "claude").returncode, json.loads((tmp_path / AUTHORS).read_text())) == (0, {"1": "claude"})
    refused = _tool(h, "wrote", "1", "codex")
    assert refused.returncode and "#1 is recorded as claude's" in refused.stderr
    edit_state(h, _ready)
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other", "serial_review_rounds": 2})[0] == 0
    later = [(e["role"], e.get("provider", "claude")) for e in h.events()[before:] if e["event"] == "start"]
    assert ("worker", "claude") in later and ("worker", "codex") not in later
    assert ("reviewer", "codex") in later and ("reviewer", "claude") not in later
    assert prs_of(h, 1)[0]["state"] == "MERGED"


@pytest.mark.parametrize("how", ["unreadable", "empty", "other content", "others can write it", "folder closed"])
def test_a_record_that_cannot_be_relied_on_stops_the_build_and_is_never_written_over(
        tmp_path: Path, monkeypatch, capsys, how: str) -> None:
    """Only a missing file means no record. A session can change the file's mode, and a file can be cut
    short: read as "nothing recorded", Codex would review Codex's pull request and the next write would
    drop every other issue's entry."""
    from test_build_serial import edit_state
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site", labels=("blocked",))
    h.codex()
    h.scenario_data = {"reviewer": {"1": ["reject", "merge"]}}
    monkeypatch.setenv("BUILD_WORKER", "codex")
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other", "serial_review_rounds": 1})[0] == 0
    record = tmp_path / AUTHORS
    assert json.loads(record.read_text()) == {"1": "codex"}
    kept = {"empty": "", "other content": '{"1": "codex", "2": ["claude"]}'}.get(how, '{"1": "codex"}')
    record.write_text(kept)
    record.chmod({"unreadable": 0, "others can write it": 0o666}.get(how, 0o600))
    record.parent.chmod(0 if how == "folder closed" else 0o700)
    edit_state(h, _ready)
    before = len(h.events())
    capsys.readouterr()
    try:
        assert run_loop(h, monkeypatch, {"reviewer_provider": "other", "serial_review_rounds": 1})[0] == 8
        said = capsys.readouterr().out
        assert "refusing to start: the record of who wrote the open pull requests" in said
        assert "chmod 600 on the file; chmod 700 on ~/.local/state/claude-build and, where it exists, the" in said
        asked = _tool(h, "providers")
        assert asked.returncode and "the record of who wrote the open pull requests" in asked.stderr
        assert _tool(h, "wrote", "2", "claude").returncode            # nor does the owner's tool write over it
    finally:
        record.parent.chmod(0o700)
        record.chmod(0o600)
    assert not [e for e in h.events()[before:] if e["event"] == "start"] and record.read_text() == kept
    assert prs_of(h, 1)[0]["state"] == "OPEN"


def test_a_session_that_hides_the_record_does_not_get_its_own_provider_as_reviewer(tmp_path: Path, monkeypatch, capsys) -> None:
    """The boundary does not cover a change of mode. Within a run the reviewer follows from what the loop
    itself started, so a worker that makes the record unreadable is still reviewed by the other provider."""
    import subprocess
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site", blocked_by=(1,))
    h.codex()
    monkeypatch.setenv("BUILD_WORKER", "codex")
    hidden = []

    def patch(mod):
        real = mod.claude.capture

        def capture(cmd, cwd, env, *rest):
            out = real(cmd, cwd, env, *rest)
            if "codex" in cmd and not hidden:     # one more command inside exactly this session's boundary
                hidden.append(subprocess.run([*cmd[:cmd.index("--") + 1], "/bin/chmod", "0", str(tmp_path / AUTHORS)],
                                             cwd=cwd, env=env).returncode)
            return out
        mod.claude.capture = capture
    try:
        assert run_loop(h, monkeypatch, {"reviewer_provider": "other"}, patch=patch)[0] == 0
    finally:
        (tmp_path / AUTHORS).chmod(0o600)
    assert hidden == [0] and starts(h, "worker") == ["codex"] and starts(h, "reviewer") == ["claude"]
    assert prs_of(h, 1)[0]["state"] == "MERGED"
    assert "#1: the record of who wrote it stays" in capsys.readouterr().out
    assert json.loads((tmp_path / AUTHORS).read_text()) == {"1": "codex"}
    assert "blocked" in h.labels(2) and "cannot be read" in h.comments(2)[-1]    # the next issue is not begun blind


def test_a_record_of_an_issue_this_build_does_not_touch_stops_nothing(tmp_path: Path, monkeypatch) -> None:
    """A pull request the owner merged by hand leaves its entry. A build without a Codex role starts and
    merges all the same, and an issue Codex began says what it needs when its turn comes."""
    from test_build_serial import edit_state
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site", labels=("blocked",))
    record = tmp_path / AUTHORS
    record.parent.mkdir(parents=True)
    record.write_text('{"99": "codex"}')
    record.chmod(0o600)
    assert run_loop(h, monkeypatch, {"reviewer_provider": "claude"})[0] == 0
    assert prs_of(h, 1)[0]["state"] == "MERGED" and json.loads(record.read_text()) == {"99": "codex"}
    edit_state(h, lambda state: state["issues"]["2"].update(labels=[
        "ready" if label == "blocked" else label for label in state["issues"]["2"]["labels"]]))
    record.write_text('{"2": "codex", "99": "codex"}')
    h.codex(allowed=False)                        # signed in, and the owner's word is not there
    assert run_loop(h, monkeypatch, {"reviewer_provider": "claude"})[0] == 0
    said = h.comments(2)[-1]
    assert "blocked" in h.labels(2) and "Codex began this issue and continues it" in said
    assert "is not in ~/.config/claude-build/codex-sessions" in said and "reviewer_provider: claude" not in said
    assert [e["issue"] for e in h.events() if e["event"] == "start"].count(2) == 0


@pytest.mark.parametrize("case", ["codex began it", "nothing begun", "a branch without a record"])
@pytest.mark.parametrize("name", ["OPENAI_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_BASE_URL"])
def test_an_input_codex_would_read_as_its_own_setting_keeps_codex_from_the_issue(tmp_path: Path, monkeypatch,
                                                                                 case: str, name: str) -> None:
    """Said before anything is recorded, so the way out the message names works. An issue Codex began stays
    Codex's: Claude would continue its branch and Codex would review a pull request it partly wrote."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("BUILD_WORKER", "codex")
    sessions = load("build_session")
    record = tmp_path / AUTHORS
    if case == "codex began it":
        record.parent.mkdir(parents=True)
        record.write_text('{"1": "codex"}')
        record.chmod(0o600)

    class Loop:
        ROOT, Blocked, CONFIG = tmp_path / "repo", type("Blocked", (Exception,), {}), {"reviewer_provider": "claude"}
        child_env = staticmethod(lambda inputs: {"PATH": "/bin", **({name: "of the application"} if inputs else {})})
        sh = staticmethod(lambda args, check=True: type("Done", (), {"returncode": int(case == "nothing begun")})())
        log = staticmethod(print)
    with pytest.raises(Loop.Blocked) as refused:
        sessions.provider_of(Loop, "worker", 1)
    said = str(refused.value)
    assert f"needs {name}, which a Codex session would read as its own setting" in said
    assert ("Codex began this issue's pull request" in said) == (case == "codex began it")
    assert ("Build this issue with Claude" in said) != (case == "codex began it")
    assert (json.loads(record.read_text()) if record.exists() else None) == (
        {"1": "codex"} if case == "codex began it" else None)


def test_the_owners_word_that_ends_during_a_run_leaves_the_next_issue_unrecorded(tmp_path: Path, monkeypatch) -> None:
    """Recorded as Codex's without a session of Codex, the issue could not go to Claude any more."""
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site", blocked_by=(1,))
    h.codex()
    monkeypatch.setenv("BUILD_WORKER", "codex")

    def patch(mod):
        real = mod.claude.capture

        def capture(cmd, *rest):
            out = real(cmd, *rest)
            (tmp_path / ".config/claude-build/codex-sessions").unlink(missing_ok=True)
            return out
        mod.claude.capture = capture
    assert run_loop(h, monkeypatch, {"reviewer_provider": "claude"}, patch=patch)[0] == 0
    assert prs_of(h, 1)[0]["state"] == "MERGED" and starts(h, "worker") == ["codex"]
    assert "blocked" in h.labels(2) and "this start gives the issue to Codex" in h.comments(2)[-1]
    assert json.loads((tmp_path / AUTHORS).read_text()) == {}
    assert _tool(h, "wrote", "2", "claude").returncode == 0                # and the owner can give it to Claude


def test_the_author_record_is_never_read_through_a_link_and_the_owners_tool_names_the_way_out(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    record, elsewhere = tmp_path / AUTHORS, tmp_path / "elsewhere.json"
    record.parent.mkdir(parents=True)
    elsewhere.write_text('{"7": "claude"}')
    elsewhere.chmod(0o600)
    record.symlink_to(elsewhere)
    refused = _tool(h, "wrote", "8", "claude")
    assert refused.returncode and "cannot be read" in refused.stderr and "chmod 600 on the file" in refused.stderr
    assert "the record of who wrote the open pull requests" in _tool(h, "providers").stderr
    assert json.loads(elsewhere.read_text()) == {"7": "claude"}
    record.unlink()
    record.write_text("{}" + " " * (1 << 20) + "x")                 # cut at the limit it would read as empty
    record.chmod(0o600)
    long = _tool(h, "wrote", "8", "claude")
    assert long.returncode and "is longer than 1 MiB" in long.stderr and record.stat().st_size == (1 << 20) + 3
    record.unlink()
    record.parent.chmod(0o500)
    try:
        closed = _tool(h, "wrote", "8", "claude")
    finally:
        record.parent.chmod(0o700)
    assert closed.returncode and f"chmod 700 {record.parent.parent} {record.parent}" in closed.stderr
    assert "Traceback" not in closed.stderr + refused.stderr


def test_a_review_codex_cannot_give_says_when_the_author_is_not_recorded(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    sessions = load("build_session")
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex/auth.json").write_text(json.dumps(LOGIN))

    class Loop:
        ROOT, Blocked, CONFIG = tmp_path / "repo", type("Blocked", (Exception,), {}), {
            "reviewer_provider": "codex", "codex_model": "gpt-x"}
        child_env = staticmethod(lambda inputs: {"PATH": "/bin"})
        sh = staticmethod(lambda args, check=True: type("Done", (), {"returncode": 0})())
        isolation = type("Isolation", (), {"owner_list": staticmethod(owner_list)})
        log = staticmethod(print)
    with pytest.raises(Loop.Blocked) as refused:
        sessions.provider_of(Loop, "reviewer", 1)
    assert "Codex reviews this issue's pull request, whose author is not recorded: " in str(refused.value)
    assert "is not in ~/.config/claude-build/codex-sessions" in str(refused.value)
    record = tmp_path / AUTHORS
    record.parent.mkdir(parents=True)
    record.write_text('{"1": "claude"}')
    record.chmod(0o600)
    with pytest.raises(Loop.Blocked) as refused:
        sessions.provider_of(Loop, "reviewer", 1)
    assert "Codex reviews this issue's pull request, which claude wrote: " in str(refused.value)


def test_an_issue_number_is_one_number_however_it_is_typed(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    record = tmp_path / AUTHORS
    record.parent.mkdir(parents=True)
    record.write_text('{"7": "codex"}')
    record.chmod(0o600)
    refused = _tool(h, "wrote", "07", "claude")
    assert refused.returncode and "#7 is recorded as codex's" in refused.stderr
    assert _tool(h, "wrote", "٧", "claude").returncode and _tool(h, "wrote", "-7", "claude").returncode
    assert _tool(h, "wrote", "0", "claude").returncode
    for long in ("9" * 5000, "0" * 5000 + "7", "1234567890"):
        refused = _tool(h, "wrote", long, "claude")
        assert refused.returncode and "Traceback" not in refused.stderr and "usage:" in refused.stderr
    assert _tool(h, "wrote", "008", "claude").returncode == 0
    assert json.loads(record.read_text()) == {"7": "codex", "8": "claude"}


def test_a_state_folder_the_owner_cannot_write_blocks_the_issue_with_the_way_out(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    folder = (tmp_path / AUTHORS).parent
    folder.mkdir(parents=True)
    folder.chmod(0o500)
    try:
        assert run_loop(h, monkeypatch, {"reviewer_provider": "claude"})[0] == 0
    finally:
        folder.chmod(0o700)
    said = h.comments(1)[-1]
    assert "blocked" in h.labels(1) and not [e for e in h.events() if e["event"] == "start"]
    assert "who writes this issue cannot be recorded" in said and f"chmod 700 {folder.parent} {folder}" in said


def test_who_wrote_a_pull_request_outlives_the_checkouts_build_folder(tmp_path: Path, monkeypatch) -> None:
    """The record is the only thing that keeps Codex from reviewing its own pull request in a later run:
    it is not in `.build`, which an owner clears to reset a build."""
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.codex()
    h.scenario_data = {"reviewer": {"1": ["reject", "reject", "merge"]}}
    monkeypatch.setenv("BUILD_WORKER", "codex")
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other", "serial_review_rounds": 1})[0] == 0
    assert "blocked" in h.labels(1) and json.loads((tmp_path / AUTHORS).read_text()) == {"1": "codex"}
    assert not list(h.repo.glob(".build/**/authors.json"))
    shutil.rmtree(h.repo / ".build")
    before = len(h.events())
    from test_build_serial import edit_state

    def ready(state):
        labels = state["issues"]["1"]["labels"]
        labels.remove("blocked")
        labels.append("ready")
    edit_state(h, ready)
    monkeypatch.setenv("BUILD_WORKER", "claude")
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other", "serial_review_rounds": 2})[0] == 0
    later = [e for e in h.events()[before:] if e["event"] == "start" and e["issue"] == 1]
    assert {e.get("provider", "claude") for e in later if e["role"] == "worker"} == {"codex"}
    assert {e.get("provider", "claude") for e in later if e["role"] == "reviewer"} == {"claude"}
    assert prs_of(h, 1)[0]["state"] == "MERGED" and json.loads((tmp_path / AUTHORS).read_text()) == {}


@pytest.mark.parametrize("worker", ["codex", "claude"])
def test_an_issue_that_needs_a_billed_key_is_not_built_by_codex(tmp_path: Path, monkeypatch, worker: str) -> None:
    """Codex signs in with OPENAI_API_KEY or CODEX_API_KEY when its environment holds one, instead of the
    subscription login (seen with the real program and one made-up key in both: the request went out with it).
    An application's own key, which its issue declares, must not make a Codex worker bill per use."""
    h = Harness(tmp_path)
    h.issue(1, "pipeline", needs="env:OPENAI_API_KEY")
    h.codex()
    (h.repo / ".env").write_text("OPENAI_API_KEY=sk-the-applications-own\n")
    monkeypatch.setenv("BUILD_WORKER", worker)
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other"})[0] == 0
    if worker == "codex":
        assert "blocked" in h.labels(1) and not prs_of(h, 1)
        assert not [e for e in h.events() if e["event"] == "start"]         # no session got the key
        assert any("needs OPENAI_API_KEY, which a Codex session would read as its own setting" in c
                   and "Build this issue with Claude" in c for c in h.comments(1))
        assert not (tmp_path / AUTHORS).exists()                            # not Codex's: nothing was recorded
        from test_build_serial import edit_state
        edit_state(h, lambda state: state["issues"]["1"].update(labels=[
            "ready" if label == "blocked" else label for label in state["issues"]["1"]["labels"]]))
        monkeypatch.setenv("BUILD_WORKER", "claude")                        # the way out the comment names
        assert run_loop(h, monkeypatch, {"reviewer_provider": "other"})[0] == 0
        assert starts(h, "worker") == ["claude"] and prs_of(h, 1)[0]["state"] == "MERGED"
        assert starts(h, "reviewer") == ["codex"]
    else:                                         # Claude builds it; the Codex reviewer gets no input of the issue
        assert prs_of(h, 1)[0]["state"] == "MERGED" and starts(h, "reviewer") == ["codex"]
    assert provider.OWN == ("OPENAI_", "CODEX_")


@pytest.mark.parametrize("kept", [False, True])
def test_the_summary_names_who_built_a_pull_request_that_an_earlier_run_left(tmp_path: Path, monkeypatch,
                                                                              kept) -> None:
    """The author is forgotten when the pull request is merged. A run that only finishes such an issue still
    says who built it, and a record that cannot be cleared stops nothing: the merge has happened."""
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.codex()
    h.scenario_data = {"reviewer": {"1": ["reject", "reject"]}}
    monkeypatch.setenv("BUILD_WORKER", "codex")
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other", "serial_review_rounds": 1})[0] == 0
    assert "blocked" in h.labels(1) and json.loads((tmp_path / AUTHORS).read_text()) == {"1": "codex"}
    from test_build_serial import edit_state

    def merged_by_the_owner(state):
        state["issues"]["1"]["labels"].remove("blocked")
        state["issues"]["1"]["labels"].append("ready")
        for pr in state["prs"].values():
            pr["state"] = "MERGED"
    edit_state(h, merged_by_the_owner)
    before = len(h.events())
    (tmp_path / AUTHORS).parent.chmod(0o500 if kept else 0o700)      # kept: the record cannot be replaced
    try:
        assert run_loop(h, monkeypatch, {"reviewer_provider": "other"})[0] == 0
    finally:
        (tmp_path / AUTHORS).parent.chmod(0o700)
    assert not [e for e in h.events()[before:] if e["event"] == "start"]
    row = next(line for line in summaries(h)[-1].splitlines() if line.startswith("| #1 "))
    assert [cell.strip() for cell in row.split("|")[-3:-1]] == ["codex", "-"] and "| merged |" in row
    assert json.loads((tmp_path / AUTHORS).read_text()) == ({"1": "codex"} if kept else {})   # kept: named in the journal


def test_build_asks_whether_the_providers_can_run_before_it_starts_the_unit(tmp_path: Path) -> None:
    """A start that the loop refuses (exit 8) leaves the unit failed, which stops the controller on that
    repository: `/build` asks first, outside the unit."""
    import subprocess
    import sys
    h = Harness(tmp_path)
    env = h.env()

    def ask(*worker):
        return subprocess.run([sys.executable, "scripts/build_session.py", "providers", *worker], cwd=h.repo, env=env,
                              capture_output=True, text=True, timeout=60)
    assert (ask().returncode, ask().stderr) == (0, "")                       # this repository reviews on Claude
    refused = ask("codex")
    assert refused.returncode == 1 and "Codex is not signed in with a subscription" in refused.stderr
    h.codex(allowed=False)
    assert "is not in ~/.config/claude-build/codex-sessions" in ask("codex").stderr
    h.codex()
    assert (ask("codex").returncode, ask("codex").stderr) == (0, "")
    assert "it is claude or codex" in ask("gemini").stderr
    assert not (h.repo / ".build/current-run.json").exists()                 # asking starts and records nothing


@pytest.mark.parametrize("case", ["not listed", "not signed in", "wrong name"])
def test_the_loop_starts_nothing_when_a_codex_role_cannot_run(tmp_path: Path, monkeypatch, capsys, case: str) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    config = {"reviewer_provider": "other"}
    if case == "not listed":
        h.codex(allowed=False)
    elif case == "not signed in":
        h.codex(login={"auth_mode": "apikey", "OPENAI_API_KEY": "sk-billed-per-use"})
    else:
        config = {"reviewer_provider": "anyone"}
    assert run_loop(h, monkeypatch, config)[0] == 8
    out = capsys.readouterr().out
    assert "refusing to start: " in out
    assert {"not listed": "`repo` is not in ~/.config/claude-build/codex-sessions", "wrong name": "it is other, claude or codex",
            "not signed in": "not signed in with a subscription"}[case] in out
    assert not [e for e in h.events() if e["event"] == "start"] and not prs_of(h, 1)


def test_a_repository_that_names_no_reviewer_gets_the_other_provider(tmp_path: Path, monkeypatch, capsys) -> None:
    """The shipped default, which the harness switches off for the other loop tests: a synced repository
    reviews on the provider that did not write the pull request, so its build refuses until the owner
    lists it for Codex."""
    from rendered import ROOT as rendered
    shipped = load_from(rendered / "scripts/build_serial.py").CONFIG        # the example names no provider
    assert (shipped["worker_provider"], shipped["reviewer_provider"]) == ("claude", "other") and shipped["codex_model"]
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    default = {key: shipped[key] for key in ("worker_provider", "reviewer_provider", "codex_model")}
    assert run_loop(h, monkeypatch, default)[0] == 8
    assert "Codex is not signed in with a subscription" in capsys.readouterr().out
    h.codex(allowed=False)
    assert run_loop(h, monkeypatch, default)[0] == 8
    assert "is not in ~/.config/claude-build/codex-sessions" in capsys.readouterr().out
    assert not [e for e in h.events() if e["event"] == "start"]
    h.codex()
    assert run_loop(h, monkeypatch, default)[0] == 0
    assert starts(h, "worker") == ["claude"] and starts(h, "reviewer") == ["codex"]
    assert prs_of(h, 1)[0]["state"] == "MERGED"


def test_a_build_without_a_codex_role_asks_for_nothing(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    assert run_loop(h, monkeypatch, {"reviewer_provider": "claude"})[0] == 0      # no ~/.codex, no list
    assert prs_of(h, 1)[0]["state"] == "MERGED" and starts(h, "reviewer") == ["claude"]


@pytest.mark.parametrize("record", ["gpt-other", "", "link"])
def test_the_summary_names_the_model_a_codex_session_reported_or_says_it_was_only_asked_for(
        tmp_path: Path, monkeypatch, capsys, record: str) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.codex()
    h.scenario_data = {"codex_model": record}
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other"})[0] == 0
    asked = h.mod.CONFIG["codex_model"]
    row = next(line for line in summaries(h)[0].splitlines() if line.startswith("| #1 "))
    out = capsys.readouterr().out
    if record == "gpt-other":
        assert "codex gpt-other |" in row and f"reviewer requested {asked}, reported gpt-other (unexpected model)" in out
    else:
        assert f"codex {asked} (asked for) |" in row and "leaked" not in row


def test_a_login_codex_renewed_in_its_session_reaches_the_owner(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.codex()
    h.scenario_data = {"codex_renews": True}
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other"})[0] == 0
    kept = json.loads((tmp_path / ".codex/auth.json").read_text())
    assert kept["tokens"] == {"access_token": "codex-login-renewed"} and kept["OPENAI_API_KEY"] == "sk-billed-per-use"


def test_a_codex_review_this_cannot_read_is_no_approval(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.codex()
    h.scenario_data = {"codex_event": json.dumps({"type": "something.new"})}
    assert run_loop(h, monkeypatch, {"reviewer_provider": "other", "serial_review_rounds": 1})[0] == 0
    [pr] = prs_of(h, 1)
    assert pr["state"] == "OPEN" and not pr.get("merge_calls") and "blocked" in h.labels(1)
