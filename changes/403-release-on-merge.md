minor
### Added
- **Release on merge for static sites (#403).** With `release_on_merge: true` in `.ship-kit.yml` the release
  workflow releases every merge to `main` itself: it deploys the merged tree with the next patch version
  written in, reads the live version, runs `smoke_command` and only then tags the commit and publishes the
  notes from the merged pull requests. No release branch, no version commit, no second merge. When a check
  fails it deploys the previous tag again and ends red; nothing is tagged, so the next merge takes the same
  version. A minor or major step stays a candidate release with `/ship`. The key needs `firebase_project`,
  `version_file`, an HTTPS `live_version_url` and `main` as the integration branch; `sync.py` refuses it
  otherwise. Repositories without the key release as before and their rendered workflow is unchanged.
  See `docs/release-verification.md`, "Release on merge".
