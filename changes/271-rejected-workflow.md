patch
- The serial loop no longer waits an hour for a required check that GitHub never creates because it rejected a
  workflow file (#271). A completed, failed run on the head that is named after a workflow file's path and ran no
  job makes a still-missing check red once every run of the commit has finished and that run is two minutes old.
  The worker's retry gets the file and the run, and a rerun on a ready PR starts a worker instead of another wait.
  Before that, and while any run is still going, a missing check stays pending.
- The kit's tests remove the template repository each test process creates (#293).
