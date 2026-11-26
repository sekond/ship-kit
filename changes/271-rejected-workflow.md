patch
- The serial loop no longer waits an hour for a required check that GitHub never creates because it rejected a
  workflow file (#271). After two minutes of waiting on a head, a required check with no check run at all is red
  when the head has a completed, failed run that is named after a workflow file's path and ran no job, and no
  other run of the commit is still going. The worker's retry gets the file and the run, and a rerun on a ready PR
  waits two minutes instead of the full wait. A check that is late, skipped or still running stays pending.
- The kit's tests remove the template repository each test process creates (#293).
