"""Use the rendered scope gate with local council service responses and no network."""
import hashlib
import importlib.util
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from harness import KIT, EXAMPLE


@pytest.mark.parametrize("change", ["provider", "task", "version"])
def test_legacy_pin_has_no_routing_authority(plan, change):
    data = plan.scope.proposal(plan.loop, plan.milestone, "ui", plan.rows)
    data["decision"] = {"kind": "low"}
    plan.scope.validate_v2_fields(data)
    if change == "task":
        data["tasks"][0]["allow_paid"] = True
    elif change == "version":
        data["version"] = 2.0
    else:
        data["provider"] = "codex"
    with pytest.raises(ValueError):
        plan.scope.validate_v2_fields(data)


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def scripts(tmp_path_factory):
    repo = tmp_path_factory.mktemp("render")
    cfg = yaml.safe_load(EXAMPLE.read_text())
    cfg["build"]["required_checks"] = ["tests"]
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump(cfg))
    subprocess.run([sys.executable, str(KIT / "sync.py"), str(repo)], check=True)
    return repo / "scripts"


@pytest.fixture
def plan(tmp_path, scripts):
    docs = tmp_path / "docs/prd"
    docs.mkdir(parents=True)
    (docs / "ui.md").write_text("Adjust footer spacing")
    (tmp_path / ".build").mkdir()
    scope = load(scripts / "build_scope.py")
    loop = SimpleNamespace(ROOT=tmp_path, REPO="example/app", scope=scope, TRACKING_PREFIX="Build: ",
                           CONFIG={"advisor_model": "", "required_checks": ["tests"]},
                           blockers=lambda i: [], input_names=lambda i: [], needs_env=lambda i: [], NEEDS=None)
    rows = [{"number": 2, "title": "Correct typo in footer", "body": "Files: app/auth.py"}]
    milestone = {"number": 1, "title": "UI"}
    return SimpleNamespace(loop=loop, scope=scope, milestone=milestone, rows=rows,
                           prd=docs / "ui.md", decision=docs / "ui.council.md",
                           report=tmp_path / ".build/council-ui.json",
                           manifest=lambda: scope.manifest(loop, milestone, "ui", rows))


def proposal(p):
    return p.scope.proposal_id(p.scope.proposal(p.loop, p.milestone, "ui", p.rows))


def record(p, change=lambda members: None, **extra):
    key = proposal(p)
    members = [{"model": name, "response": f"Checked {area} against the tests.\nScope: {key}\nVERDICT: SOUND"}
               for name, area in zip(["openai/gpt", "google/gemini", "xai/grok"], ["login", "timeouts", "forms"])]
    change(members)
    p.report.write_text(json.dumps({"stage1": members, **extra}))
    report = hashlib.sha256(p.report.read_bytes()).hexdigest()
    p.decision.write_text(f"Council complete: {key} report {report}\n## Orchestrator response\n"
                          "No revisions requested for the login form.")


@pytest.mark.parametrize("body", [
    "Update payments", "Files: src/auth/Login.tsx", "Change access control", "Fix checkout",
    "Fix typo and rotate the API key", "### Summary\nFix typo\n### Done when\n- [ ] Refund the charge",
])
def test_sensitive_issue_with_advisor_off_cannot_freeze(plan, body):
    plan.rows[0]["body"] = body
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


@pytest.mark.parametrize("body", [
    "Write stored data", "Save user preferences", "Files: data/migrations/next.sql", "Use a new data source",
    "Source: partner", "Files: src/importer.py", "unknown risk", "Fix typo and clear all saved addresses",
    "Correct typo and add a new CSV import", "Change retry logic, then correct the typo", "Also do the other thing",
])
def test_stored_data_new_sources_and_plain_work_call_no_council_by_their_wording(plan, body):
    """The owner's decision of 2026-12-26 (#399): sensitive is authentication and secrets, money and payments."""
    plan.rows[0]["body"] = body
    data = plan.manifest()
    assert data["risks"] == [] and data["decision"]["kind"] == "low"
    plan.prd.with_suffix(".advisor.md").write_text("COUNCIL: yes — check impact")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


@pytest.mark.parametrize("change,area,route", [
    ("Fix typo", "site/footer.html", "/issue"),
    ("Change retry logic, then correct the typo", "pipeline/fetch.py", "/issue"),
    ("Fix typo and clear all saved addresses", "site/footer.html", "/issue"),
    ("Correct typo and add a new CSV import", "site/footer.html and src/importer.py", "/issue"),
    ("Fix the label of the checkout button", "site/footer.html", "/build"),
    ("Fix typo", "src/auth/Login.tsx", "/build"),
    ("Fix typo", "the footer of every page (tbd which)", "/build"),
    ("Layout of the footer, still undecided", "site/footer.html", "/build"),
    ("Make the search case-sensitive", "site/search.js", "/issue"),              # no decision is open here
    ("Check which of the pages is sensitive", "site/search.js", "/build"),
])
def test_without_a_list_the_two_word_signals_decide_direct_entry(scripts, change, area, route):
    result = subprocess.run([sys.executable, str(scripts / "standalone_review.py"), "route", "--issues", "1",
                             "--assessment", "low", "--change", change, "--area", area],
                            check=True, capture_output=True, text=True)
    assert result.stdout.strip() == route


@pytest.mark.parametrize("listed,body,risks", [
    (["src/auth/"], "Reword the page about logins, sessions and saved passwords\nFiles: site/practice.html", []),
    (["src/auth/"], "Fix typo\nFiles: site/a.html, src/auth/Login.tsx", ["sensitive path src/auth/Login.tsx"]),
    (["**/payments/**", ".env*"], "Fix typo\nFiles: payments/fees.py", ["sensitive path payments/fees.py"]),
    (["**/payments/**", ".env*"], "Fix typo\nFiles: .env.example", ["sensitive path .env.example"]),
    (["src/auth/"], "Change how login tokens are refreshed", ["auth/security"]),      # no path named: the words
    ([], "Raise the prices on the pricing page\nFiles: site/pricing.html", []),      # the owner listed nothing
    ([], "Raise the prices on the pricing page", ["money"]),
    # The line shapes the preflight reads, a folder without its slash, a name without a dot (first review of #413).
    (["functions/"], "Fix typo\n- Files: functions/_middleware.ts", ["sensitive path functions/_middleware.ts"]),
    (["functions/"], "Fix typo\n**Files:** `functions/_middleware.ts` (new)", ["sensitive path functions/_middleware.ts"]),
    (["src/auth/"], "Fix typo\nFiles: src/auth", ["sensitive path src/auth", "auth/security"]),   # and by its name
    (["lib/pages/"], "Fix typo\nFiles: lib/pages", ["sensitive path lib/pages"]),
    (["src/auth/login.py"], "Fix typo\nFiles: src/", ["sensitive path src/"]),         # the folder holds a listed file
    (["Dockerfile"], "Fix typo\nFiles: Dockerfile, site/x.html", ["sensitive path Dockerfile"]),
    # The shapes real issues use around a path (second review of #413).
    (["functions/"], "Fix typo\nFiles: functions/{api,_middleware}.ts, site/a.html",
     ["sensitive path functions/_middleware.ts", "sensitive path functions/api.ts"]),
    (["functions/"], "Fix typo\nFiles: site/{de,fr}.json, lib/{a,b}/c.py", []),
    (["functions/"], "Fix typo\nFiles: functions/_middleware.ts:12", ["sensitive path functions/_middleware.ts"]),
    (["functions/"], "Fix typo\nFiles: functions/a.ts#L10-L20", ["sensitive path functions/a.ts"]),
    (["functions/"], "Fix typo\nFiles: **functions/a.ts**", ["sensitive path functions/a.ts"]),
    (["functions/"], "Fix typo\nFiles: [functions/a.ts](https://example.org/blob/a.ts)", ["sensitive path functions/a.ts"]),
    (["functions/"], "Fix typo\nFiles: [a.ts](functions/a.ts)", ["sensitive path functions/a.ts"]),
    (["functions/"], "Fix typo\nFiles: (functions/a.ts)", ["sensitive path functions/a.ts"]),
    (["functions/"], "Fix typo\nFiles: [functions/a.ts]", ["sensitive path functions/a.ts"]),
    (["functions/"], "Fix typo\nFiles: site/a.html;functions/a.ts", ["sensitive path functions/a.ts"]),
    (["functions/"], "Fix typo\nFiles: functions/$id.ts", ["sensitive path functions/$id.ts"]),
    (["functions/"], "Fix typo\nFiles: see functions/a.ts, as agreed", ["sensitive path functions/a.ts"]),
    (["functions/"], "Fix typo\nFiles: _functions/a.ts_, *functions/b.ts*", ["sensitive path functions/a.ts", "sensitive path functions/b.ts"]),
    (["functions/"], "Fix typo\nFiles: ~~functions/a.ts~~ <code>functions/b.ts</code>", ["sensitive path functions/a.ts", "sensitive path functions/b.ts"]),
    (["functions/"], "Fix typo\nFiles: “functions/a.ts” → functions\\b.ts", ["sensitive path functions", "sensitive path functions/a.ts"]),
    (["functions/"], "Fix typo\nFiles: site/a.html (new, small), functions/a.ts (edit) and more", ["sensitive path functions/a.ts"]),
    (["functions/"], "Fix typo\nFiles: functions/a/{b,{c,d}}.ts", ["sensitive path functions/a/"]),
    (["app/[id]/"], "Fix typo\nFiles: app/[id]/page.tsx", ["sensitive path app/[id]/page.tsx"]),
    (["app/api/"], "Fix typo\nFiles: app/[id]/page.tsx, app/(shop)/cart.tsx", []),
    # What is not clearly a path does not switch the wording off.
    (["src/auth/"], "Rotate the login tokens\nFiles: the login module (v1.2)", ["auth/security"]),
    (["src/auth/"], "Rotate the login tokens\nFiles: site/x.html and more", ["auth/security"]),
    (["src/auth/"], "Rotate the login tokens\nFiles: lib/session", ["auth/security"]),
    (["src/auth/"], "Rotate the login tokens\nFiles: site/x.html (new), lib/b.py", []),
    (["src/auth/"], "Reword the login page\r\nFiles: site/practice.html\r\nDone\r\n", []),   # as the web editor saves it
    (["functions/"], "Fix typo\r\nFiles: functions/api.ts\r\n", ["sensitive path functions/api.ts"]),
    # A glob counts by its folder. `src/styles/*` is the folder; any other glob leaves the wording in charge too.
    (["functions/"], "Fix typo\nFiles: functions/*.ts", ["sensitive path functions/*.ts"]),
    (["functions/auth/"], "Fix typo\nFiles: functions/**/*.ts", ["sensitive path functions/**/*.ts"]),
    (["/src/middleware.ts"], "Fix typo\nFiles: src/middle*.ts", ["sensitive path src/middle*.ts"]),   # it begins like a listed path
    (["/.env.local"], "Fix typo\nFiles: .env*", ["sensitive path .env*"]),
    (["**/webhooks/**"], "Fix typo\nFiles: **/webhooks/**", ["sensitive path **/webhooks/"]),
    (["/src/middleware.ts"], "Rotate the login tokens\nFiles: **/middleware.ts", ["auth/security"]),   # a leading *: the wording
    # A folder that is itself on the list, in every form of the entry (third review of #413).
    (["**/webhooks/**"], "Fix typo\nFiles: lib/webhooks/", ["sensitive path lib/webhooks/"]),
    (["**/webhooks/**"], "Fix typo\nFiles: lib/webhooks/*, site/a.html", ["sensitive path lib/webhooks/"]),
    (["**/webhooks/**"], "Fix typo\nFiles: lib/webhooks", ["sensitive path lib/webhooks"]),
    (["src/*/keys/**"], "Fix typo\nFiles: src/a/keys/", ["sensitive path src/a/keys/"]),
    (["**/webhooks/**"], "Fix typo\nFiles: lib/", []),
    (["/src/auth/"], "Fix typo\nFiles: **src/auth/**", ["sensitive path src/auth/"]),        # a folder in bold
    (["/lib/a.ts"], "Fix typo\nFiles: lib/a.ts(new), lib/b.ts->lib/c.ts", ["sensitive path lib/a.ts"]),
    # A path inside brackets, and a `*` that stands for nothing (fourth review of #413).
    (["/src/mw.ts"], "Fix typo\nFiles: src/a.ts (only if needed, see src/mw.ts)", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: src/a.ts (new, src/mw.ts)", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: components (src/mw.ts, src/a.ts)", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: (src/a.ts, src/mw.ts)", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: **src/mw.ts, src/a.ts**", ["sensitive path **src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: a new step (for example `src/mw.ts`)", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: src/a.ts (new, src/m*.ts)", ["sensitive path src/m*.ts"]),
    (["functions/"], "Fix typo\nFiles: helpers (functions/x.ts, lib/a.ts)", ["sensitive path functions/x.ts"]),
    (["functions/"], "Fix typo\nFiles: helpers (functions/, lib/)", ["sensitive path functions/"]),
    (["app/(shop)/"], "Fix typo\nFiles: [page.tsx](app/(shop)/cart/page.tsx)", ["sensitive path app/"]),
    (["/.env"], "Fix typo\nFiles: .env*", ["sensitive path .env*"]),
    (["/src/.env"], "Fix typo\nFiles: src/.env*, site/a.html", ["sensitive path src/.env*"]),
    (["/src/mw.ts"], "Fix typo\nFiles: src/mw.ts*", ["sensitive path src/mw.ts*"]),
    (["/src/mw.ts"], "Fix typo\nFiles: src/mw.ts?", ["sensitive path src/mw.ts?"]),
    (["src/webhooks/"], "Fix typo\nFiles: src/webhooks*", ["sensitive path src/webhooks*"]),
    (["/src/mw.ts"], "Fix typo\nFiles: src/a.ts (new), lib/b.ts (see docs/x.md)", []),
    # Whatever stands around it, a file named in full is compared.
    (["/src/mw.ts"], 'Fix typo\nFiles: ["src/a.ts", "src/mw.ts"]', ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: «src/mw.ts» | =src/a.ts", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: src/a.ts (new: {src/mw.ts}; old: lib/b.ts)", ["sensitive path src/mw.ts"]),
    (["/pay.ts"], "Fix typo\nFiles: app/[id]/pay.ts, lib/(x)/pay.ts", []),                    # part of a longer name is none
    (["/functions/"], "Rotate the login tokens\nFiles: site/styles/*, public/img/**", []),
    (["/functions/"], "Rotate the login tokens\nFiles: site/*.html", ["auth/security"]),
    # A folder and an entry that is meant in every folder: it cannot be told, so the wording is judged.
    (["functions/", ".env*"], "Fix typo\nFiles: site/styles/*, public/img/", []),
    (["functions/", ".env*"], "Rotate the login tokens\nFiles: site/styles/*", ["auth/security"]),
    (["functions/", ".env*"], "Fix typo\nFiles: lib/functions/", ["sensitive path lib/functions/"]),
    # A file that is not named from the repository's root (#414): its name or the rest of it is compared.
    (["/src/mw.ts"], "Fix typo\nFiles: src/a.ts, mw.ts", ["sensitive path mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: .../mw.ts", ["sensitive path mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: ../src/mw.ts", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: @/src/mw.ts", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: ../../src/mw.ts, site/a.html", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: lib/../src/mw.ts", ["sensitive path src/mw.ts"]),      # `..` further in
    (["/src/mw.ts"], "Fix typo\nFiles: ./../src/mw.ts, lib/z.ts (see lib/.../mw.ts)",
     ["sensitive path mw.ts", "sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Rotate the login tokens\nFiles: site/../site/a.html", ["auth/security"]),
    (["src/*.ts"], "Fix typo\nFiles: index.ts", ["sensitive path index.ts"]),
    (["src/*.ts", "/src/mw.ts"], "Fix typo\nFiles: ./index.ts, ./mw.ts", []),                 # `./` says the root
    (["/src/mw.ts"], "Fix typo\nFiles: README.md, site/mw.html, lib/mw.tsx", []),            # another file's name is none
    (["functions/", "/src/mw.ts"], "Rotate the login tokens\nFiles: README.md, index.ts", []),  # a root file stays clear
    # Where such a name starts is not said, so the wording is read as well.
    (["/src/mw.ts"], "Fix typo\nFiles: ../site/a.html", []),
    (["/src/mw.ts"], "Rotate the login tokens\nFiles: ../site/a.html", ["auth/security"]),
    (["/src/mw.ts"], "Rotate the login tokens\nFiles: @/site/a.html", ["auth/security"]),
    (["/src/mw.ts"], "Rotate the login tokens\nFiles: site/a.html (see ../site/b.html)", ["auth/security"]),
    (["/src/mw.ts"], "Rotate the login tokens\nFiles: site/a.html", []),
    # What a note in brackets names, in the shapes that slipped through.
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts (+src/mw.ts)", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts (src/mw.ts.)", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts (see ../src/mw.ts)", ["sensitive path src/mw.ts"]),
    (["/app/[...x].ts"], "Fix typo\nFiles: lib/z.ts (see app/[...x].ts)",
     ["sensitive path app/", "sensitive path app/[...x].ts"]),
    (["/docker/Dockerfile"], "Fix typo\nFiles: lib/z.ts (needs Dockerfile)", ["sensitive path Dockerfile"]),
    (["/src/new", "/src/see"], "Fix typo\nFiles: lib/z.ts (new), lib/y.ts (see lib/x.ts)", []),   # a note's plain words
    # A name that begins or ends with a sign is compared as it stands and without it (first review of #445).
    (["+page.server.ts"], "Fix typo\nFiles: src/routes/login/+page.svelte (+page.server.ts)", ["sensitive path +page.server.ts"]),
    (["**/+page.server.ts"], "Fix typo\nFiles: src/routes/login/+page.svelte (+page.server.ts)",
     ["sensitive path +page.server.ts"]),
    (["lib/a-"], "Fix typo\nFiles: lib/z.ts (lib/a-)", ["sensitive path lib/a-"]),
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts (src/mw.ts-)", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts, +src/mw.ts", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts, src/mw.ts-", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: +../src/mw.ts", ["sensitive path src/mw.ts"]),         # second review of #445
    (["/src/mw.ts"], "Rotate the login tokens\nFiles: +../site/a.html", ["auth/security"]),
    (["/src/mw.ts"], "Fix typo\nFiles: +src/m*.ts", ["sensitive path src/m*.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts (_src/mw.ts_)", ["sensitive path src/mw.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts (../src/m*.ts)", ["sensitive path src/m*.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: foo@/src/mw.ts", []),                                  # a folder named foo@
    # A glob and braces inside a note.
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts (src/m*.ts)", ["sensitive path src/m*.ts"]),
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts (src/mw.*)", ["sensitive path src/mw.*"]),
    (["/src/mw.ts"], "Fix typo\nFiles: lib/z.ts ({mw,b}.ts)", ["sensitive path mw.ts"]),
    (["/src/mw.ts"], "Rotate the login tokens\nFiles: lib/z.ts (site/*.html)", ["auth/security"]),
    (["/src/mw.ts"], "Fix typo\nFiles: ./.../mw.ts, src/.../b.ts", ["sensitive path mw.ts"]),
    # Still not compared (docs/build-system.md): a name with a blank, and more than the rest of `.../a/b.ts`.
    # Both leave the naming unclear, so the wording is read. In a note a name with a blank is read as two words and stays clear.
    (["/docs/my file.md"], "Fix typo\nFiles: docs/my file.md", []),
    (["/docs/my file.md"], "Rotate the login tokens\nFiles: docs/my file.md", ["auth/security"]),
    (["/docs/my file.md"], "Rotate the login tokens\nFiles: lib/z.ts (docs/my file.md)", []),
    (["/src/mw.ts"], "Fix typo\nFiles: .../a/src/mw.ts", []),
    (["/src/mw.ts"], "Rotate the login tokens\nFiles: .../a/src/mw.ts", ["auth/security"]),
    (["payments/"], "Rotate the login tokens\nFiles: fees.py", []),       # a folder entry: the bare name stays clear
])
def test_with_the_repositorys_list_the_paths_decide(plan, listed, body, risks):
    plan.loop.CONFIG["sensitive_paths"] = listed
    plan.prd.write_text("Adjust the login page and the payment form")       # with a list the plan's wording is not read
    plan.rows[0].update(title="Update the page", body=body)
    if risks:
        with pytest.raises(ValueError, match="council"):
            plan.manifest()
        assert plan.scope.proposal(plan.loop, plan.milestone, "ui", plan.rows)["risks"] == risks
    else:
        assert plan.manifest()["decision"]["kind"] == "low"


@pytest.mark.parametrize("path,entries,on", [
    ("functions/auth/b.py", ["**/auth/"], True), ("auth/x.py", ["**/auth/"], True), ("src/oauth/x.py", ["**/auth/"], False),
    ("functions/auth/c.py", ["functions/auth"], True), ("functions/authors/c.py", ["functions/auth"], False),
    ("src/authors/x.py", ["src/auth/"], False), ("src/auth/x.py", ["./src/auth/"], True),
    ("./src/auth/x.py", ["src/auth/"], True), ("src/auth/x.py", ["src/*/"], True),
    ("app/[id]/pay.ts", ["app/[id]/pay.ts"], True), ("app/i/pay.ts", ["app/[id]/pay.ts"], False),
    ("app/[id]/x/pay.ts", ["app/[id]/"], True), ("src/auth/y.py", ["src/**/auth/"], True),
    ("src/x/auth/y.py", ["src/**/auth/"], True), ("lib/payments/fee.py", ["**/payments/**"], True),
    ("payments/fee.py", ["**/payments/**"], True), (".env.example", [".env*"], True),
    # As in .gitignore: a name without a slash is meant in every folder, an entry with one from the root.
    ("site/.env", [".env*"], True), ("site/.env", ["/.env*"], False), (".env", ["/.env*"], True),
    ("docker/Dockerfile", ["Dockerfile"], True), ("docker/Dockerfile", ["./Dockerfile"], False),
    ("lib/auth/x.py", ["auth/"], True), ("lib/oauth/x.py", ["auth/"], False), ("src/auth/x.py", ["/src/auth/"], True),
    ("lib/src/auth/x.py", ["src/auth/"], False), ("anything/at/all.py", ["**"], True),
    ("functions/auth/Zugänge.py", ["functions/auth/"], True), ("Dockerfile", ["Dockerfile"], True),
    # Braces are written out; an empty segment and `/./` are read as one slash (second review of #413).
    ("src/auth/x.py", ["src/{auth,pay}/"], True), ("src/pay/x.py", ["src/{auth, pay}/"], True),
    ("src/page/x.py", ["src/{auth,pay}/"], False), ("lib/a.env", ["*.{env,pem}"], True),
    ("src/auth/x.py", ["src//auth/"], True), ("src/auth/x.py", ["src/./auth/"], True), ("src//auth/x.py", ["src/auth/"], True),
    # A folder: by its name, and with its slash by what lies below it. None: a `*` leaves that open.
    ("src/auth", ["src/auth/"], True), ("src", ["src/auth/login.py"], True), ("src/", ["src/auth/login.py"], True),
    ("site/", ["src/auth/"], False), ("src/authors/", ["src/auth"], False), ("site/", ["**/payments/**"], None),
    ("site/", ["/.env*"], False), ("site/", [".env*"], None), ("src/a/", ["src/*/secrets.py"], None),
    ("src/", ["src/*/secrets.py"], True), ("lib/auth/", ["auth/"], True), ("site/", ["/.env*", "site/pay/"], True),
    ("site/a.html", [], False), ("site/a.html", ["Dockerfile", "src/auth/"], False),
    # A folder that is itself on the list, whatever the form of the entry (third review of #413).
    ("lib/webhooks/", ["**/webhooks/**"], True), ("webhooks/", ["**/webhooks/**"], True),
    ("lib/webhooks", ["**/webhooks/**"], True), ("lib/webhooks/", ["webhooks/"], True),
    ("lib/webhooks/", ["**/webhooks/"], True), ("src/a/keys/", ["src/*/keys/**"], True),
    ("lib/", ["**/webhooks/**"], None), ("lib/a.ts", ["**/webhooks/**"], False), ("src/auth", ["src/auth/**"], True),
])
def test_an_entry_is_a_file_a_folder_or_a_glob(scripts, path, entries, on):
    risk = load(scripts / "build_risk.py")
    assert risk.listed(path, entries) is on and risk.listed(path, entries, written=True) is on


@pytest.mark.parametrize("path,entries,on", [
    # A glob someone wrote: by its folder, and by how a listed path begins. None: its own leading `*`, or one in the entry.
    ("functions/*.ts", ["functions/"], True), ("functions/**/*.ts", ["functions/auth/"], True),
    ("src/middle*.ts", ["/src/middleware.ts"], True), (".env*", ["/.env.local"], True),
    ("src/middle*.ts", ["src/auth/"], False), ("site/*.html", ["/functions/"], False), ("site/*.html", ["functions/"], None),
    ("site/*.html", ["/sitemap.xml"], False), ("functions/*.ts", ["/functionsx/a.py"], False),
    ("**/middleware.ts", ["/src/middleware.ts"], None), ("*.md", ["src/auth/"], None), ("*.md", [], False),
    ("**/payments/**", ["**/payments/**"], True), ("**/payments/", ["**/payments/**"], True),
    ("functions/*.ts", ["*.ts"], True), ("src/auth/*.py", ["**/auth/*.py"], True), ("functions/*.ts", ["*.py"], None),
    # The `*` may stand for nothing.
    (".env*", ["/.env"], True), (".env*", [".env"], True), ("src/.env*", ["/src/.env"], True),
    ("src/mw.ts*", ["/src/mw.ts"], True), ("src/mw.ts?", ["/src/mw.ts"], True), ("src/webhooks*", ["src/webhooks/"], True),
    ("**src/mw.ts", ["/src/mw.ts"], True), ("site/*.html", ["/site.html"], False), (".envx*", ["/.env"], False),
])
def test_a_glob_in_an_issue_is_compared_by_how_it_begins(scripts, path, entries, on):
    assert load(scripts / "build_risk.py").listed(path, entries, written=True) is on


@pytest.mark.parametrize("name,entries,on", [
    # A name without any folder that someone wrote may be a file somewhere below: an entry that ends in it counts (#414).
    ("mw.ts", ["/src/mw.ts"], True), ("mw.ts", ["./src/mw.ts"], True), ("mw.ts", ["src/{mw.ts,b.ts}"], True),
    ("mw.ts", ["src/*.ts"], True), ("Dockerfile", ["/docker/Dockerfile"], True), ("auth", ["src/auth/"], True),
    ("auth", ["src/auth"], True), ("auth/", ["src/auth/"], True), ("package.json", ["/functions/index.ts", "/functions/package.json"], True),
    ("mw.tsx", ["/src/mw.ts"], False), ("w.ts", ["/src/mw.ts"], False), ("README.md", ["/src/mw.ts", "src/auth/"], False),
    ("README.md", ["**/payments/**", "functions/", "/keys/"], False), ("mw.ts", [], False),
])
def test_a_name_without_a_folder_someone_wrote_is_compared_with_how_an_entry_ends(scripts, name, entries, on):
    risk = load(scripts / "build_risk.py")
    assert risk.listed(name, entries, written=True) is on
    assert risk.listed(name, entries) is False                                   # the merge: a changed file lies where it lies
    assert risk.listed("lib/" + name, entries, written=True) is False            # with its folder the name says where


@pytest.mark.parametrize("path,entries", [("docs/what?.md", ["*.md"]), ("conf?/secrets.json", ["secrets.json"]),
                                          ("a*b/x.py", ["/a*b/"]), ("notes/*.txt", ["notes/"])])
def test_a_real_file_name_is_compared_as_it_is(scripts, path, entries):
    assert load(scripts / "build_risk.py").listed(path, entries) is True         # the merge: `?` and `*` are characters


@pytest.mark.parametrize("text,files,paths,clear", [
    ("src/a.py (new), `site/x.html`", True, ["src/a.py", "site/x.html"], True),
    ("src/auth/, .env.example, /site/x.html.", True, ["src/auth/", ".env.example", "site/x.html"], True),
    ("site/practice.html\r", True, ["site/practice.html"], True),
    ("lib/{de,fr}.json; src/a.py:12, **src/b.py**", True, ["lib/de.json", "lib/fr.json", "src/a.py", "src/b.py"], True),
    ("src/styles/*, public/img/**, docs/**/*", True, ["src/styles/", "public/img/", "docs/"], True),
    ("app/[id]/page.tsx, app/(shop)/x.tsx, _layout.tsx, __init__.py, a/$id.ts", True,
     ["app/[id]/page.tsx", "app/(shop)/x.tsx", "_layout.tsx", "__init__.py", "a/$id.ts"], True),
    ("(src/a.py), [src/b.py]", True, ["src/a.py", "src/b.py"], True),
    ("**src/auth/**, *lib/hooks/*, **/payments/**", True, ["src/auth/", "lib/hooks/", "**/payments/"], False),
    ("src/auth", True, ["src/auth"], False), ("Dockerfile, site/x.html", True, ["Dockerfile", "site/x.html"], False),
    ("the login module (v1.2)", True, ["v1.2", "the", "login", "module"], False),
    ("src/a.py and src/b.py", True, ["src/a.py", "and", "src/b.py"], False),
    ("site/*.html", True, ["site/*.html"], False), ("**/payments/**", True, ["**/payments/"], False),
    ("lib/a.ts(new), lib/b.ts->lib/c.ts", True, ["lib/a.ts(new)", "lib/a.ts", "new", "lib/b.ts", "lib/c.ts"], False),
    ("src/a.ts (see src/b.ts, v1.2)", True, ["src/a.ts", "see", "src/b.ts", "v1.2"], False),
    ("src/a.ts (new; see src/b.ts)", True, ["src/a.ts", "new", "see", "src/b.ts"], False),
    ("src/a.ts (see src/b.ts)", True, ["src/b.ts", "src/a.ts"], True),            # the note is set aside, its path compared
    ("(src/a.ts, src/m*.ts)", True, ["src/a.ts", "src/m*.ts"], False), ("src/a.ts)", True, ["src/a.ts"], True),
    ("[a.py](src/a.py)", True, ["a.py", "src/a.py"], False),
    ("public/practice.html docs/DESIGN.md", False, ["public/practice.html", "docs/DESIGN.md"], True),
    ("app/(shop)/page.tsx, index.html", False, ["app/(shop)/page.tsx", "index.html"], True),
    ("site/footer.html and src/importer.py", False, ["site/footer.html", "and", "src/importer.py"], False),
    ("e.g.", False, ["e.g"], False), ("and/or", False, ["and/or"], False), ("Dockerfile", False, ["Dockerfile"], False),
    ("https://example.com/a.html", False, ["https", "example.com/a.html"], False),
    # Not from the repository's root (#414): the rest is given back as well, and the naming is unclear.
    ("../src/mw.ts", True, ["src/mw.ts", "../src/mw.ts"], False), (".../mw.ts", True, ["mw.ts", ".../mw.ts"], False),
    ("@/src/mw.ts", True, ["src/mw.ts", "@/src/mw.ts"], False), ("@/src/mw.ts", False, ["src/mw.ts", "@/src/mw.ts"], False),
    ("../../src/mw.ts, site/a.html", True, ["src/mw.ts", "../../src/mw.ts", "site/a.html"], False),
    ("lib/../src/mw.ts", True, ["src/mw.ts", "lib/../src/mw.ts"], False),
    ("@scope/pkg/a.ts, ./src/mw.ts", True, ["@scope/pkg/a.ts", "./src/mw.ts"], True),     # a folder `@scope`, and `./` is the root
    # A note's inside: a path with what stands at its ends, a bracketed name, a word that is no plain lowercase one.
    ("lib/z.ts (+src/mw.ts)", True, ["+src/mw.ts", "src/mw.ts", "lib/z.ts"], True),
    ("lib/z.ts (src/mw.ts.)", True, ["src/mw.ts.", "src/mw.ts", "lib/z.ts"], True),
    ("lib/z.ts (src/mw.ts-)", True, ["src/mw.ts-", "src/mw.ts", "lib/z.ts"], True),
    ("src/routes/+page.svelte (+page.server.ts)", True, ["+page.server.ts", "page.server.ts", "src/routes/+page.svelte"], True),
    ("lib/z.ts (src/m*.ts)", True, ["src/m", ".ts", "src/m*.ts", "lib/z.ts"], False),       # a glob in a note, a brace in one
    ("lib/z.ts ({mw,b}.ts)", True, [".ts", "mw.ts", "b.ts", "lib/z.ts"], True),
    ("lib/z.ts, +src/mw.ts", True, ["lib/z.ts", "+src/mw.ts", "src/mw.ts"], True),          # a sign in front: both forms
    ("-old/a.ts", True, ["-old/a.ts", "old/a.ts"], True), ("../", True, ["../"], False),
    ("foo@/a.ts", True, ["foo@/a.ts"], True), ("+../src/mw.ts", True, ["src/mw.ts", "+../src/mw.ts", "../src/mw.ts"], False),
    ("lib/z.ts (see app/[...x].ts)", True, ["app/", "...x", ".ts", "app/[...x].ts", "lib/z.ts"], True),
    ("lib/z.ts (needs Dockerfile)", True, ["Dockerfile", "lib/z.ts"], True), ("lib/z.ts (new)", True, ["lib/z.ts"], True),
    ("lib/z.ts (see ../src/mw.ts)", True, ["../src/mw.ts", "src/mw.ts", "lib/z.ts"], False),
])
def test_what_an_area_and_a_files_line_name(scripts, text, files, paths, clear):
    assert load(scripts / "build_risk.py").named(text, files) == (paths, clear)


def test_the_files_lines_are_read_as_the_preflight_reads_them(scripts):
    body = "Fix typo\n- Files: a/one.py\n**Files:** a/two.py\n> * files: a/three.py, a/four.py\nSee Files: in the text"
    risk, preflight = load(scripts / "build_risk.py"), load(scripts / "build_preflight.py")
    assert risk.FILES.pattern == preflight.FILES.pattern
    assert risk.files_of(body) == (["a/one.py", "a/two.py", "a/three.py", "a/four.py"], True)
    assert risk.files_of("No such line") == ([], True)


def test_cosmetic_changes_with_issue_fields_stay_lightweight(plan):
    plan.rows[0]["body"] = ("### Summary\nAdjust footer spacing and color\n### Priority\nP2\n### Area\nsite\n"
                            "### Done when\n- [ ] A test fails against current code and passes against the fix\n"
                            "- [ ] Correct spelling in footer\nFiles: site/footer.html, site/app.css\n"
                            "### Links\n- **Claude Chat:**\n- **Claude Design:**\n- **Review doc:**")
    assert plan.manifest()["decision"]["kind"] == "low"


def test_cosmetic_plan_is_lightweight_until_advisor_escalates_or_prd_changes(plan):
    plan.rows[0]["body"] = "Files: styles.css"
    assert plan.manifest()["decision"]["kind"] == "low"
    advisor = plan.prd.with_suffix(".advisor.md")
    advisor.write_text("COUNCIL: yes — check impact")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()
    advisor.write_text("Advisor not reached")
    plan.prd.write_text("Adjust footer spacing and rotate credentials")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


@pytest.mark.parametrize("change", [
    lambda m: m[1].update(scope="stale"),
    lambda m: m.pop(), lambda m: m[1].update(model="other/GPT"), lambda m: m[1].update(model=" "),
    lambda m: m[1].update(response=None), lambda m: m[1].update(response="VERDICT: SOUND"),
    lambda m: m[1].update(response=m[0]["response"]), lambda m: m[1].update(error="timeout"),
    lambda m: m[1].update(response="Error: service unavailable\n" + m[1]["response"]),
    lambda m: m[1].update(status="pending"), lambda m: m[1].update(model="bad model/gemini"),
    lambda m: m[1].update(response=m[1]["response"].replace("SOUND", "REVISE")),
    lambda m: m[1].update(response="VERDICT: REVISE\n" + m[1]["response"]),
    lambda m: m[1].update(response=m[1]["response"].replace("Scope: ", "Scope: stale")),
    lambda m: m.append({"model": "extra", "response": "pending"}),
])
def test_partial_duplicate_unresolved_or_stale_council_is_held(plan, change):
    record(plan, change)
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


@pytest.mark.parametrize("extra", [
    {"scope": "stale"}, {"stage3": {"response": "Chair response unavailable"}},
    {"status": "pending"}, {"stage3": {"response": "New blocker.\nVERDICT: REVISE"}},
    {"stage3": {"error": "unavailable"}}, {"stage3": None},
    {"stage3": {"response": "VERDICT: PENDING"}}, {"stage3": {"response": "pending"}},
    {"stage3": {"response": "Scope: stale\nVERDICT: SOUND"}},
    {"stage3": {"response": "VERDICT: REVISE\nVERDICT: SOUND"}},
    {"stage3": {"response": "Error: provider unavailable"}},
    {"stage3": {"response": "VERDICT: SOUND", "status": "pending"}},
    {"stage3": {"response": "VERDICT: SOUND", "verdict": "REVISE"}},
    {"stage3": {"response": "VERDICT: SOUND", "scope": "stale"}},
    {"stage3": {"response": "STATUS: pending\nVERDICT: SOUND"}},
    {"stage3": {"response": "REVISE"}},
])
def test_unresolved_report_holds_even_with_three_complete_responses(plan, extra):
    record(plan, **extra)
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


def test_assessments_can_discuss_error_handling_and_timeout_tests(plan):
    def discuss(members):
        members[0]["response"] = ("Error handling and timeout tests cover the failed request.\n"
                                  + members[0]["response"])
    record(plan, discuss, stage3={"response": f"Error handling checked.\nScope: {proposal(plan)}\nVERDICT: SOUND"})
    assert plan.manifest()["decision"]["kind"] == "council"


@pytest.mark.parametrize("reason", ["go for it", "just do it", "I said go", "go ahead please",
                                    "go ahead with this", "please proceed as planned", "no review necessary"])
def test_generic_instruction_is_not_an_owner_rationale(plan, reason):
    plan.decision.write_text(f"Owner exception: waive council for {proposal(plan)} report none because {reason}")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


def test_changed_decision_or_late_result_invalidates_owner_exception(plan):
    record(plan, stage3={"response": "Resubmit with corrected prices.\nVERDICT: REVISE"})
    key = hashlib.sha256(plan.report.read_bytes()).hexdigest()
    plan.decision.write_text(f"Owner exception: waive council for {proposal(plan)} report {key} because "
                             "Production prices remain unchanged by the typo fix.")
    assert plan.manifest()["decision"]["kind"] == "owner"
    plan.report.write_text("changed")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


def test_unresolved_or_truncated_orchestrator_response_is_held(plan):
    record(plan)
    header = plan.decision.read_text().split("No revisions")[0]
    for incomplete in ("", "pending", "left for the owner: confirm account handling"):
        plan.decision.write_text(header + incomplete)
        with pytest.raises(ValueError, match="council"):
            plan.manifest()


def test_council_binds_prd_issues_and_report_without_copying_private_text(plan):
    record(plan)
    data = plan.manifest()
    assert data["decision"]["kind"] == "council"
    assert "Checked login" not in json.dumps(data) and "Files: app/auth.py" not in json.dumps(data)
    plan.rows[0]["body"] += " plus a test"
    with pytest.raises(ValueError, match="council"):
        plan.manifest()
    record(plan)
    plan.prd.write_text("New billing form")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


def test_only_explicit_owner_exception_for_this_proposal_with_rationale(plan):
    prefix = f"Owner exception: waive council for {proposal(plan)} report none because "
    for bad in ["go", prefix, prefix + "go", prefix + "pending", prefix + "approved", prefix + "yes just go"]:
        plan.decision.write_text(bad)
        with pytest.raises(ValueError, match="council"):
            plan.manifest()
    plan.decision.write_text(prefix + "Council service outage during urgent login repair")
    assert plan.manifest()["decision"]["kind"] == "owner"
    plan.milestone["number"] = 2
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


OUTAGE = {"stage1": [], "stage2": [], "metadata": {},
          "stage3": {"model": "error", "response": "All models failed to respond. Please try again."}}


def failed_request(plan):
    request = plan.report.with_suffix(".in.json")
    request.write_text(json.dumps({"content": f"Review this.\nScope: {proposal(plan)}\n\n===== PRD =====\nPrivate"}))
    plan.report.write_text(json.dumps(OUTAGE))
    return request


def test_all_models_down_is_an_unreviewed_decision_bound_to_this_request(plan):
    request = failed_request(plan)
    data = plan.manifest()
    assert data["decision"] == {"kind": "unavailable", "reason": "no assessments",
                                "request": hashlib.sha256(request.read_bytes()).hexdigest(),
                                "report": hashlib.sha256(plan.report.read_bytes()).hexdigest()}
    assert "Private" not in json.dumps(data) and data["risks"]
    plan.prd.write_text("Another plan")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


@pytest.mark.parametrize("change", ["missing", "partial", "object", "pending", "part", "revise",
                                    "stage2", "stale", "mixed", "unknown", "duplicate"])
def test_failed_review_never_disguises_missing_or_conflicting_evidence(plan, change):
    req = failed_request(plan)
    if change == "missing":
        req.unlink()
    elif change == "object":
        plan.report.write_text("{}")
    elif change in ("pending", "part"):
        plan.report.with_suffix("." + change).touch()
    elif change == "stale":
        req.write_text(req.read_text().replace(proposal(plan), "0"*64))
    elif change == "mixed":
        plan.report.with_suffix(".failure").write_text("timeout")
    elif change == "unknown":
        plan.report.write_text("invalid")
    elif change == "duplicate":
        plan.report.write_text('{"stage1":[{"verdict":"REVISE"}],' + json.dumps(OUTAGE)[1:])
    else:
        changes = {"partial": {"stage1": [{"model": "a", "response": "VERDICT: REVISE"}]},
                   "revise": {"verdict": "REVISE"}, "stage2": {"stage2": [{"ranking": "A"}]}}
        plan.report.write_text(json.dumps(OUTAGE | changes[change]))
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


@pytest.mark.parametrize("code,body,reason", [
    (28, b"000", "timeout"), (7, b"000", "unreachable"), (6, b"000", "unreachable"),
    (52, b"000", "no response"), (0, b"204", "no response"), (0, b"503", "HTTP 503"),
])
def test_transport_failure_has_a_scoped_receipt(plan, scripts, monkeypatch, code, body, reason):
    app = load(scripts / "build_preflight.py")
    monkeypatch.setenv("LLM_COUNCIL_URL", "http://example.test")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=code, stdout=body))
    app.consult(plan.loop.ROOT, "ui", proposal(plan), plan.rows)
    result = plan.manifest()["decision"]
    assert result["kind"] == "unavailable" and result["reason"] == reason
    with pytest.raises((OSError, ValueError)):
        app.consult(plan.loop.ROOT, "ui", proposal(plan), plan.rows)
    plan.report.write_text(json.dumps({"verdict": "REVISE"}))
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


@pytest.mark.parametrize("body", [b'{"verdict":"REVISE"}200', b'{"stage1":[]200', b'{"status":"pending"}202'])
def test_partial_or_pending_http_results_never_allow_automatic_continuation(plan, scripts, monkeypatch, body):
    app = load(scripts / "build_preflight.py")
    monkeypatch.setenv("LLM_COUNCIL_URL", "http://example.test")
    responses = iter([b'{"id":"abc"}200', body])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=next(responses)))
    if body.endswith(b"202"):
        with pytest.raises(ValueError, match="pending"):
            app.consult(plan.loop.ROOT, "ui", proposal(plan), plan.rows)
        assert plan.report.with_suffix(".pending").exists()
    else:
        app.consult(plan.loop.ROOT, "ui", proposal(plan), plan.rows)
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


def test_completed_exchange_keeps_valid_review_and_never_resubmits(plan, scripts, monkeypatch):
    app = load(scripts / "build_preflight.py")
    monkeypatch.setenv("LLM_COUNCIL_URL", "http://example.test")
    record(plan)
    answer, note = plan.report.read_bytes(), plan.decision.read_text()
    plan.report.unlink()
    plan.decision.unlink()
    calls = []

    def respond(command, **kw):
        calls.append(command[-1])
        return SimpleNamespace(returncode=0, stdout=(b'{"id":"abc"}' if len(calls) == 1 else answer) + b"200")

    monkeypatch.setattr(subprocess, "run", respond)
    app.consult(plan.loop.ROOT, "ui", proposal(plan), plan.rows)
    assert calls == ["http://example.test/api/conversations", "http://example.test/api/conversations/abc/message"]
    with pytest.raises(ValueError, match="council"):
        plan.manifest()
    plan.decision.write_text(note)
    assert plan.manifest()["decision"]["kind"] == "council"
    with pytest.raises(ValueError, match="existing council"):
        app.consult(plan.loop.ROOT, "ui", proposal(plan), plan.rows)
    assert len(calls) == 2


@pytest.mark.parametrize("problem", ["timeout", "error", "empty", "missing"])
def test_endpoint_discovery_outage_does_not_leave_pending(plan, scripts, monkeypatch, problem):
    app = load(scripts / "build_preflight.py")
    monkeypatch.delenv("LLM_COUNCIL_URL", raising=False)

    def discover(cmd, **kwargs):
        if problem == "timeout":
            raise subprocess.TimeoutExpired(cmd, 15)
        if problem == "error":
            raise subprocess.CalledProcessError(1, cmd)
        if problem == "missing":
            raise FileNotFoundError
        return ""

    monkeypatch.setattr(subprocess, "check_output", discover)
    app.consult(plan.loop.ROOT, "ui", proposal(plan), plan.rows)
    assert plan.manifest()["decision"]["kind"] == "unavailable"
    assert not plan.report.with_suffix(".pending").exists()


@pytest.mark.parametrize("body", [b"403", b"401", b"202", b'{"verdict":"REVISE"}200'])
def test_transport_error_cannot_override_refusal_or_pending(scripts, monkeypatch, body):
    app = load(scripts / "build_preflight.py")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=28, stdout=body))
    with pytest.raises(ValueError):
        app.post("http://example.test", b"{}", 30)


def test_message_timeout_keeps_local_conversation_reference(plan, scripts, monkeypatch):
    app = load(scripts / "build_preflight.py")
    monkeypatch.setenv("LLM_COUNCIL_URL", "http://example.test")
    responses = iter([(0, b'{"id":"abc"}200'), (28, b"000")])

    def send(*args, **kwargs):
        rc, data = next(responses)
        return SimpleNamespace(returncode=rc, stdout=data)

    monkeypatch.setattr(subprocess, "run", send)
    app.consult(plan.loop.ROOT, "ui", proposal(plan), plan.rows)
    assert plan.report.with_suffix(".id").read_text() == "abc"
    assert plan.manifest()["decision"]["reason"] == "timeout"
