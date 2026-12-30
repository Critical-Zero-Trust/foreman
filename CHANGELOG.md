# Changelog

Format: one entry per release, newest first. Breaking changes come first in each entry. Versions
follow semantic versioning. Any release may break the interface, and a release that does carries a
migration note.

## [0.1.0]

The first release, a preview.

### Breaking

- None.

### Added

- `dispatch/dispatchctl`: a record of each task given to a worker, a seal for its acceptance check,
  and `confirm --run`, which runs the check again.
- `proof/prove`: scripted stand-in workers and negative controls for four properties of the check.
- `locks/hold`: advisory locks with leases.
- `claude/`: the method as rule modules and agent roles, an example profile and the render tool.

### Changed

- None.

### Fixed

- None.

### Tested on

- Mac17,3 (Apple M5, arm64), macOS 27.3.1: Python 3.13.18 and 3.9.6, bash 3.2.57, git 2.54.0. No third-party libraries.
- The same Mac, Debian 13 container (aarch64): Python 3.13.18, bash 5.2.37, git 2.39.5. No third-party libraries.
- The same Mac, macOS 27.3.1: Claude Code CLI 2.1.358, one small task with one worker. Claude Desktop not tested.

### Evidence

- Proof: run `proof/prove` and read the four evidence files.
