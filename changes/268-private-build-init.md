patch
### Fixed
- Serial builds now recognize the dedicated service's `claude-build-init` under
  `PrivatePIDs=yes`. The loop verifies its parent, command line and cgroup before starting.
  Direct services still require the loop to be the service's main process.
