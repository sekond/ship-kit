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
