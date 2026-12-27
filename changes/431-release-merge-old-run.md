patch
### Fixed

- **An old `/ship` run whose revert was released is not deployed again (#431).** With release on merge, a
  `/ship` release whose tag was never made, then reverted, then run again had a `VERSION` above every tag, so
  its jobs could deploy its commit over the revert's release. `route` and the `deploy` job's guard now also
  refuse when a tagged commit already contains the run's commit.
- The guard names a `VERSION` that does not hold X.Y.Z; before, it ended in a traceback.
- The message after a failed tag write says what a rerun does when another run took that version's tag: it
  releases the tree as the next version.
