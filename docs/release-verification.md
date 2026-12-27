# Release verification

Choose the release behavior in `.ship-kit.yml` before the next release. Re-sync and review
the rendered workflow and scripts together. Old settings still render, but a release
without a production version check or an explicit publication-only decision stops before
tagging. A placeholder `VERSION` of `0.0.0` does not start a release.

Use `/ship` to land the release PR on main (or the final promotion PR for staged
projects). Before tagging, Actions requires a matching merged PR, the same tree as
its head, and the previous main commit in the head's history. A direct VERSION push
cannot release. A manual retry requires this same evidence for the current version.

## Publication only

For a project that publishes a GitHub Release without deploying to production, set
`publication_only: true`. Remove `firebase_project`, `deploy_workflow`, `deploy_paths`,
`smoke_command` and `live_version_url`. Combining these settings with publication only
fails validation. The smoke job records that no deployment is claimed. The milestone
can then record the published issues.

## Production

Serve the exact contents of `VERSION` from the deployed build at a public HTTPS URL.
For version `1.2.3`, return plain text `1.2.3` or a JSON object with `"version": "1.2.3"`.
Generate the marker in the same build and publish it with the artifact. A separate
endpoint reading the repository's current branch cannot establish what is live.
Keep the marker out of long-lived caches. Use an endpoint without credentials or redirects.

For an existing push deployment, add the marker URL and keep any functional checks.

```yaml
deploy_workflow: deploy.yml
live_version_url: https://example.org/version.txt
smoke_command: python3 scripts/smoke_check.py --base https://example.org
```

For direct Firebase Hosting, replace `deploy_workflow` with `firebase_project: my-project`.
Set the Actions secret `FIREBASE_SERVICE_ACCOUNT` before releasing. The Firebase action
publishes the verified commit to the live channel. Missing credentials fail validation.

For deployments managed outside GitHub Actions, configure `smoke_command` and
`live_version_url` and leave both deployment keys unset. This mode checks the live
result only. The workflow never initiates the external deployment.

The smoke job waits 30 seconds, then checks the marker against the release version.
A stale 200, missing marker, timeout, redirect or other failure blocks the milestone.
The optional functional command runs next with `$VERSION` set and must also succeed.
A failure can occur after publication or deployment. Inspect the live system before retrying.

## Release on merge

For a static site, a text change should not need a release branch, a version commit and a second merge.
With `release_on_merge: true` every merge to `main` is released by the same workflow (#403):

```yaml
firebase_project: my-project
version_file: public/version.txt
live_version_url: https://example.org/version.txt
smoke_command: python3 scripts/smoke_check.py --base https://example.org
release_on_merge: true
```

`sync.py` refuses the key with incomplete settings, by the rules the release workflow applies itself. It
needs `firebase_project` (and no `deploy_workflow`): only a deployment the release workflow makes itself
can be made again for the previous release. It needs `version_file`, where the workflow writes the
version at deployment, an HTTPS `live_version_url` that serves it, and `main` as the integration branch.
A repository without the key releases as before, and its rendered workflow is unchanged.

What one merge does (`scripts/release_merge.py run`, in the job `merge`):

1. The version is the newest version tag plus one patch step. `VERSION` on `main` is not read for it and
   not changed: no version commit lands on `main`.
2. The notes are the titles of the pull requests merged since that tag. A commit that no merged pull
   request brought to `main` starts no release: its run ends red before anything is deployed, and the
   next merge releases it with the rest.
3. The merged tree is deployed with the version written into `VERSION` and `version_file` in the
   runner's checkout. The deploy command is the Firebase CLI with the service account, which is what
   the Firebase action of a candidate release runs.
4. The live version is read up to four times, 30 seconds apart, and then `smoke_command` runs with
   `$VERSION` set. This is the repository's smoke check: the workflow cannot run a skill, so the smoke
   part of the verify skill has to be this command. The service account and the GitHub token are not in
   its environment. That is weaker than a candidate release, where smoke is a job without them: here the
   credentials file and the checkout's token are on the runner while the command runs.
5. Only then the commit is tagged and the GitHub Release is published. No milestone is filed for a
   release on merge. When the tag or the notes cannot be written, the new tree is live and the run ends
   red and says so: run it again. Without the tag the rerun deploys the same tree as the same version
   and tags it; with the tag it only writes the notes. When that version's tag sits on another commit
   (made by hand in between), the rerun releases this tree as the next version, or does nothing when
   the tagged commit already contains it; the message says so. A version tag made by hand on a
   commit counts as its release: its run deploys nothing and publishes the notes.

When the deployment, the live version or the smoke command fails, the previous tag is deployed again by
the same routine, with its own version written in, and its live version is read. The run ends red in
both cases and says which: the previous release is live again, or it could not be put back and what
production serves is unknown. "The previous tag" is the newest version tag, also when that is a `/ship`
release whose own deployment or smoke check failed after it was tagged. The deploy command and the smoke
command run in a process group of their own and are ended with everything they started when their time
is up (20 and 15 minutes), so a deployment that hangs cannot finish after the previous release is back. Nothing was tagged, so the next merge takes the same version. The change
that failed is still on `main`: the next merge is released together with it, so mend or revert it first.
To release `main` again without a new merge (a smoke check that failed for a reason outside the tree),
run the failed run again, or start the Release workflow by hand: a run by hand releases `main` as it is
now whenever `main` is ahead of the newest tag. The jobs of a `/ship` release deploy the commit that set
`VERSION`, so they run only while that release is the one that should be live: its version is above
every tag, or its commit holds the newest tag, and no tagged commit contains it. An older `/ship` run
that is run again takes the other path and releases nothing. "Re-run failed jobs" keeps the old run's
route, so its jobs ask again by themselves: the `tag` job before it makes a tag, the `deploy` job before
it deploys. Both refuse when a newer version tag exists or when a later release already contains the
commit. The second rule is for one order of events (#431): the `/ship` release's tag was never made, its
revert was released on merge, and the old run is run again; its `VERSION` is then above every tag, and
only the history says it was overtaken. Without the question in the `tag` job the old run would tag its
commit as the newest release, and a later merge whose smoke check fails would be put back to it. The
`route` job fetches the history for that question when a commit would otherwise take the candidate's
jobs. A `VERSION` that does not hold X.Y.Z makes both jobs refuse with that reason. What is
left: an old run whose tag already exists passes the `tag` job and writes its release notes again before
the `deploy` job refuses, and a lower version tag made by hand on a commit after an unfinished `/ship`
release keeps that release from finishing: a merge's run and a run started by hand both stop, and the
`tag` job's message names the way out, which is to delete that tag and start the Release workflow by hand. A `git revert` of a `/ship` release lowers `VERSION` and is released on merge
like any other change, as the next patch.

Each run depends only on its commit and on the tags it finds when it starts. GitHub keeps one waiting
run per concurrency group, so of three merges in a minute the second run can be replaced by the third:

| Case | Result |
|---|---|
| Two merges, both runs execute | two tags in order |
| The first run is replaced by the second | one release for both, notes name both pull requests |
| An older commit is run again after a newer release | nothing to do, green |
| A released commit is run again | nothing to do, green |

A minor or major step stays a candidate release with `/ship`: a push that changes `VERSION` takes the
jobs described above, unchanged. Its notes cover what merges released since the last such release (the
tag `VERSION` names). Its version must be above the newest tag (`release_candidate.py prepare`
refuses another), because the tags run ahead of `VERSION` by the patches released on merge. When such a
release did not finish (`VERSION` above the newest tag), merges are not released until it is: run the
Release workflow by hand for it. Before the first release (`VERSION` 0.0.0, no tag) a merge releases nothing.

Review and the required checks before a merge are unchanged, and a change to a sensitive path takes the
sensitive lane before it can merge. What is released without a second look is what was merged.

## Path-filtered workflows

Every listed workflow must be active. Its latest deployment on `main` must be a successful
push run on the verified SHA. A skipped `workflow_run` companion is ignored. Cancellations,
failed pushes and API errors stop confirmation. Pending or missing deployments are polled
for up to ten minutes per workflow.

If a workflow deliberately skips pushes with unchanged inputs, list **all** its inputs.
For example, the following configuration permits backend reuse on a frontend-only release.

```yaml
deploy_workflow: [deploy-backend.yml, deploy-frontend.yml]
deploy_paths:
  deploy-backend.yml: [backend, shared, package-lock.json]
live_version_url: https://example.org/version.json
```

The previous deployment must be an ancestor. Git tree entries for each listed file or
directory and the workflow file must match, including modes and all directory contents.
Use literal paths relative to the repository root, without trailing slashes or globs.
The frontend above always requires the exact SHA. Include build scripts, configuration,
version markers, shared dependencies and reusable workflows when they affect the build.
Omit the mapping for a workflow if its inputs cannot be fully enumerated or depend on
mutable external state. In that case, arrange for a push deployment on every release.
