patch
### Changed

- The serial loop says at its start when the main checkout names no complete commit identity (`git
  config user.name` and `user.email`): a session's commit takes that identity, and without one it fails
  wherever git cannot guess. `docs/build-system.md` names `build.boundary_read` for git settings that a
  checkout or the owner's `~/.gitconfig` includes from a file.
