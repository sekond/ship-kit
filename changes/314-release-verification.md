minor

### Changed

- Production releases require an HTTPS `live_version_url` even with a custom smoke command. Set `publication_only: true` only for projects without a production deployment. See [release verification](docs/release-verification.md) for migration (#315).
- Require configured Firebase credentials and confirm each external deployment against the release commit. Path-filtered workflows may reuse an ancestor with matching declared inputs and workflow file (#314).
