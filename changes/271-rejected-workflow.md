patch
- The serial loop no longer waits an hour for a required check that GitHub never creates because it rejected the
  workflow file (#271). A completed, failed run on the head that is named after a workflow file's path and ran no
  job makes the missing check red at once; the worker's retry gets the file and the run, and a rerun on a ready PR
  starts a worker instead of another wait. A check that has not started yet stays pending.
- The kit's tests remove the template repository each test process creates (#293).
