"""The lane a request takes, by risk and size (#402): one function, three lanes."""
from __future__ import annotations

import importlib.util
import itertools

from types import SimpleNamespace

import pytest

from rendered import ROOT


@pytest.fixture(scope="module")
def risk():
    spec = importlib.util.spec_from_file_location("build_risk", ROOT / "scripts/build_risk.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def issue(n, title="Fix the footer spacing", files="site/footer.css", extra="", labels=("feature", "ready")):
    body = f"Done when: it works.\n{extra}" + (f"Files: {files}\n" if files else "")
    return {"number": n, "title": title, "body": body, "labels": list(labels)}


LISTED = ["src/auth/", "**/payments/**", ".env*"]


def test_one_to_three_plain_issues_take_the_direct_lane(risk) -> None:
    assert risk.lane([issue(1)], LISTED) == ("direct", "1 issue, nothing sensitive, no decision left open")
    assert risk.lane([issue(n) for n in (1, 2, 3)], LISTED) == ("direct", "3 issues, nothing sensitive, no decision left open")
    assert risk.lane([issue(1)], [])[0] == "direct" and risk.lane([issue(1)], None)[0] == "direct"


@pytest.mark.parametrize("rows, reason", [
    ([issue(n) for n in (1, 2, 3, 4)], "4 issues, and a direct run takes one to three"),
    ([issue(1), issue(2, files="")], "#2 has no `Files:` line"),
    ([issue(1, extra="Which format is still unclear.\n")], "#1 leaves a decision open"),
    ([issue(1, labels=("feature", "ready", "tbd"))], "#1 leaves a decision open"),
    ([issue(1, extra="Needs: env:API_BASE\n")], "#1 has a `Needs:` line"),
    ([issue(1, files="site/footer.css, .github/workflows/tests.yml")], "#1 changes a workflow file"),
    ([issue(1, labels=("feature",))], "#1 is not labelled `ready`"),
    ([issue(1, labels=("feature", "blocked"))], "#1 is not labelled `ready`"),
    ([], "there is no issue yet")])
def test_the_limits_of_the_direct_lane_lead_to_a_plan(risk, rows, reason) -> None:
    assert risk.lane(rows, LISTED) == ("planned", reason)


@pytest.mark.parametrize("text", [
    "- An unknown family prints `unknown family: <name>` on stderr and exits with 2.",
    "- Handles a sensitive default.", "- A high-risk input is rejected.", "- `UnknownUnit` is raised."])
def test_an_error_case_in_the_criteria_is_no_open_decision_for_the_lane(risk, text) -> None:
    """#433: /issue's wider word test stays as it is; the lane reads only the words for a decision not taken."""
    assert risk.open_decision(text) and not risk.open_decision(text, narrow=True)
    assert risk.lane([issue(1, extra=text + "\n")], LISTED)[0] == "direct"
    assert risk.judged(["site/a.css"], text, LISTED) == ("planned", "leaves a decision open")


@pytest.mark.parametrize("label, lane", [("unknown", "direct"), ("high-risk", "direct"), ("tbd", "planned"),
                                         ("open-question", "planned")])
def test_a_label_is_read_by_the_lanes_own_words(risk, label, lane) -> None:
    assert risk.lane([issue(1, labels=("feature", "ready", label))], LISTED)[0] == lane


@pytest.mark.parametrize("text", [
    "The format is undecided.", "Output format: TBD", "The separator is to be decided.", "Open question: the order.",
    "Open questions remain.", "Which format is still unclear.", "The wording is ambiguous.", "It is uncertain which one.",
    "The format is to-be-decided.", "The format is to be\ndecided.", "An open\n  question: the order.",
    "The separator is to  be decided.", "The format is to be determined.", "The order is to be defined."])
def test_the_words_for_a_decision_nobody_took_still_lead_to_a_plan(risk, text) -> None:
    assert risk.lane([issue(1, extra=text + "\n")], LISTED) == ("planned", "#1 leaves a decision open")


@pytest.mark.parametrize("globs, row, reason", [
    # A sensitive change described in harmless words: the path decides.
    (LISTED, issue(7, title="Tidy the form", files="src/auth/form.ts"), "#7 is sensitive (sensitive path src/auth/form.ts)"),
    (LISTED, issue(7, title="Fix typo", files="lib/payments/total.py, docs/a.md"),
     "#7 is sensitive (sensitive path lib/payments/total.py)"),
    # Without a list the two word signals decide.
    (None, issue(7, title="Rotate the login tokens"), "#7 is sensitive (auth/security)"),
    (None, issue(7, title="Show the price on the invoice"), "#7 is sensitive (money)"),
    # With a list and no `Files:` line nothing says where the change lands: the wording is judged.
    (LISTED, issue(7, title="Rotate the login tokens", files=""), "#7 is sensitive (auth/security)"),
    # A label is a deliberate classification, with or without a list.
    (LISTED, issue(7, labels=("feature", "ready", "auth")), "#7 is sensitive (auth/security)"),
    ([], issue(7, labels=("billing", "ready")), "#7 is sensitive (money)")])
def test_what_is_sensitive_takes_the_sensitive_lane(risk, globs, row, reason) -> None:
    assert risk.lane([row], globs) == ("sensitive", reason)
    assert risk.lane([issue(1), row, issue(3)], globs) == ("sensitive", reason), "one sensitive issue decides for all"


def test_alarming_words_on_a_harmless_path_stay_direct_where_the_repository_keeps_a_list(risk) -> None:
    row = issue(1, title="Reword the page about logins and prices", files="site/pricing.html")
    assert risk.lane([row], LISTED)[0] == "direct" and risk.lane([row], [])[0] == "direct"
    assert risk.lane([row], None)[0] == "sensitive"


def test_sensitive_comes_before_size_and_before_what_a_worker_cannot_start_from(risk) -> None:
    rows = [issue(n) for n in (1, 2, 3)] + [issue(4, files="src/auth/a.ts", labels=("feature",), extra="Needs: env:X\n")]
    assert risk.lane(rows, LISTED) == ("sensitive", "#4 is sensitive (sensitive path src/auth/a.ts)")


def test_the_owners_word_raises_the_lane_and_lowers_none(risk) -> None:
    plain, hot = [issue(1)], [issue(1, files="src/auth/a.ts")]
    assert risk.lane(plain, LISTED, "planned") == ("planned", "a plan was asked for or is under way")
    assert risk.lane(plain, LISTED, "sensitive") == ("sensitive", "the owner asked for the council")
    assert risk.lane([issue(1, files="")], LISTED, "sensitive") == ("sensitive", "the owner asked for the council")
    for asked in ("direct", "planned", "sensitive"):
        assert risk.lane(hot, LISTED, asked)[0] == "sensitive", "nothing lowers a sensitive change"
    assert risk.lane([issue(n) for n in range(1, 5)], LISTED, "direct")[0] == "planned", "nor a plan to a direct run"
    assert risk.lane([issue(1, files="")], LISTED, "direct") == ("planned", "#1 has no `Files:` line")


def test_the_lane_is_sensitive_exactly_where_the_plans_screen_names_a_sensitive_issue(risk) -> None:
    """One judgement for the plan's council and for the lane: the same calls on the same issues."""
    titles = ["Fix the footer spacing", "Rotate the login tokens", "Show the price", "Reword the page about logins"]
    files = ["site/footer.css", "src/auth/form.ts", "lib/payments/total.py", "", "site/*.html", "functions/", ".env.local"]
    labels = [("feature", "ready"), ("ready", "billing"), ("ready", {"name": "security"}), ("ready", "tbd")]
    seen = set()
    for globs, title, named, marks in itertools.product((None, [], LISTED, ["functions/", ".env*"]), titles, files, labels):
        row = issue(1, title=title, files=named, labels=marks)
        council = risk.reasons({"title": ""}, "", [row], "", globs)
        got = risk.lane([row], globs)[0]
        assert (got == "sensitive") == bool(council), (globs, title, named, council, got)
        seen.add(got)
    assert seen == {"direct", "planned", "sensitive"}


def test_a_label_alone_sends_a_plan_to_the_council_and_the_lane_to_sensitive(risk) -> None:
    """A label is a deliberate classification: with a list and a harmless `Files:` line it still decides,
    for the plan's council exactly as for the lane, whether the row carries names or GitHub's objects."""
    for marks in (["ready", "billing"], [{"name": "ready"}, {"name": "security"}]):
        row = issue(1, labels=marks)
        assert risk.reasons({"title": ""}, "", [row], "", LISTED), marks
        assert risk.lane([row], LISTED)[0] == "sensitive", marks
        assert risk.touched(["site/footer.css"], "Fix the footer", LISTED, True, marks), marks
    assert not risk.reasons({"title": ""}, "", [issue(1)], "", LISTED)
    assert not risk.reasons({"title": ""}, "", [{"number": 1, "title": "Fix the footer", "body": "Files: a.css"}], "", LISTED)


@pytest.mark.parametrize("named, workflow", [
    (".github/workflows/tests.yml", True), ("./.github/workflows/tests.yml", True), (".github/actions/setup/action.yml", True),
    (".github/workflows/", True), (".github/", True), (".github", True), (".github/workflows/*.yml", True),
    (".github/*/tests.yml", True), ("**/*.yml", True),
    # #429: a glob that begins with a wildcard reaches a file of any ending there, as the loop's push check reads it
    ("**/*.sh", True), ("?github/workflows/a.yml", True), ("*.py", True), ("**/setup/*", True), ("*", True),
    (".git*/workflows/x", True), (".github/w*/deploy.sh", True), (".github/?orkflows/a.yml", True),
    (".github/labels.yml", False), (".github/ISSUE_TEMPLATE/", False), ("site/workflows/a.yml", False),
    ("docs/*.md", False), ("site/", False), ("site/**/*.yml", False), (".github/?/a.yml", False),
    (".github/workflow", False), (".github/wx*/a.yml", False), ("?site/**", False), ("", False),
])
def test_a_workflow_or_action_file_however_it_is_named_is_no_direct_run(risk, named, workflow) -> None:
    assert risk.workflow(named) is workflow
    got = risk.lane([issue(1, files=f"site/footer.css, {named}")], LISTED) if named else ("direct", "")
    said = "names files by a pattern that can match a workflow file" if "*" in named or "?" in named else "changes a workflow file"
    assert (got == ("planned", f"#1 {said}")) is workflow, got


@pytest.mark.parametrize("files, lane", [
    ("site/a.css, `*.yml*`", "planned"), ("`*deploy*`", "planned"), ("`*workflows/*`, site/a.css", "planned"),
    ("`site/a.css` `**deploy**`", "planned"), ("`site/a.css, *.sh*`", "planned"),
    # Outside backticks GitHub shows the word in italics or bold, and so it is read: a file, emphasised.
    ("*site/a.css*", "direct"), ("**site/a.css**, site/b.css", "direct"), ("site/a.css (*new*)", "direct"),
    ("`site/a.css`, `site/*.css`", "direct")])
def test_a_glob_with_a_star_at_both_ends_counts_as_written_in_backticks(risk, files, lane) -> None:
    """#429, from its review: `bare` reads `*deploy*` as emphasis and drops the stars, so the lane never saw the glob."""
    got = risk.lane([issue(1, files=files)], LISTED)
    assert got[0] == lane and (lane == "direct" or got[1] == "#1 names files by a pattern that can match a workflow file"), got


def test_the_lane_and_the_loop_mean_the_same_workflow_folders(risk) -> None:
    text = (ROOT / "scripts/build_session.py").read_text()
    assert f"WORKFLOWS = {risk.WORKFLOWS!r}".replace("'", '"') in text


def scope_with(risk, changed, issue, globs=("work/",), code=0):
    """build_scope and what `unscreened` reads of the loop: the list, the branch's changed files, the issue."""
    spec = importlib.util.spec_from_file_location("build_scope", ROOT / "scripts/build_scope.py")
    scope = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scope)
    loop = SimpleNamespace(CONFIG={} if globs is None else {"sensitive_paths": list(globs)}, INTEGRATION="main",
                           sh=lambda args, check=False: SimpleNamespace(returncode=code, stdout="\0".join(changed) + "\0"),
                           live_issue=lambda n: issue)
    return scope, loop


def test_what_a_branch_changed_is_judged_by_the_list_and_the_issues_own_words(risk) -> None:
    plain = {"title": "Export", "body": "Files: src/export.py\n", "labels": [{"name": "ready"}]}
    named = {"title": "Export", "body": "Files: work/out.txt\n", "labels": [{"name": "ready"}]}
    labelled = dict(plain, labels=[{"name": "security"}])
    hot = ["src/export.py", "work/out.txt"]
    for issue, refused in ((plain, True), (labelled, True), (named, False)):
        scope, loop = scope_with(risk, hot, issue)
        assert bool(scope.unscreened(loop, 1, "abc")) is refused, issue
    scope, loop = scope_with(risk, hot, plain)
    assert scope.unscreened(loop, 1, "abc").startswith("issue-1 changes sensitive path work/out.txt, and its issue names nothing sensitive")
    for changed, globs in ((["src/export.py"], ("work/",)), (hot, ()), (hot, None)):   # nothing listed changed, an empty list, no list
        scope, loop = scope_with(risk, changed, plain, globs)
        assert scope.unscreened(loop, 1, "abc") == ""
    scope, loop = scope_with(risk, ["work/a\nb.txt"], plain)                           # a line break in a file's name
    assert "work/a\nb.txt" in scope.unscreened(loop, 1, "abc")


def test_what_cannot_be_compared_or_read_is_not_pushed(risk) -> None:
    plain = {"title": "Export", "body": "Files: src/export.py\n"}
    scope, loop = scope_with(risk, ["work/out.txt"], plain, code=128)
    assert scope.unscreened(loop, 1, "abc") == "issue-1 could not be compared with the integration branch, so its changed paths are unknown"
    scope, loop = scope_with(risk, ["work/out.txt"], {})
    assert scope.unscreened(loop, 1, "abc") == ("issue-1 changes sensitive path work/out.txt, and issue #1 could not be read, "
                                                "so whether it names them is unknown")
    scope, loop = scope_with(risk, ["work/out.txt"], plain, None, code=128)             # no list: the check is off
    assert scope.unscreened(loop, 1, "abc") == ""
