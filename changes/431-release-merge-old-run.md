patch
### Fixed

- **An old `/ship` run whose revert was released is not released again (#431).** With release on merge, a
  `/ship` release whose tag was never made, then reverted, then run again had a `VERSION` above every tag, so
  its jobs could deploy its commit over the revert's release. `route` and the guard now also refuse when a
  tagged commit already contains the run's commit, and the candidate's `tag` job asks the guard before it
  makes the tag, so the old run cannot tag its commit as the newest release either.
- The guard names a `VERSION` that does not hold X.Y.Z; before, it ended in a traceback. A git command that
  ran out of time is reported with its reason, too.
- The message after a failed tag or notes write says what a rerun does in each case: without the tag it
  deploys and tags again, with the tag it only writes the notes, and when the tag sits on another commit it
  releases the tree as the next version.
