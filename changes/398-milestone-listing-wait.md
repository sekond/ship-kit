patch
### Fixed

- The release's milestone job no longer fails right after it filed the issues. It read the milestone's members
  in the call after the last write, and GitHub's listing did not show all of them yet: two releases of
  26 December ended red at "Incomplete membership" with tag, publication, deployment and live check green, and
  passed unchanged on the second attempt. `release_milestone.py` now reads the members again every 5 seconds
  for up to 60 before it stops, and the message then names the issues it expected and the ones listed. A
  milestone that stays incomplete is still never closed.
