patch
### Fixed

- `/ship` refuses release settings the release workflow would refuse, before a release branch exists. Until now
  only `release.yml` applied the rules of `release_deploy.py validate`, after the version commit was on `main`:
  a release of 26 December was merged with `firebase_project` set and no `live_version_url`, the workflow
  stopped, and because it refuses changed settings for a version already set, the fix shipped as the next
  version. `release_candidate.py range` (the first command of `/ship`) and `prepare` now call the same rules and
  stop with `release settings: <the workflow's message>`. Whether the repository has the secret
  `FIREBASE_SERVICE_ACCOUNT` they ask GitHub; a login that cannot read secret names gets one line saying that
  part was not checked.

### Added

- `bin/kit-status <repo>` prints one line when the repository's release settings would be refused. The exit
  code is unchanged.
