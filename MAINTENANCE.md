# Maintenance policy

Maintained by one person. This policy says what to expect, so that expectations are the same for
everyone.

## Supported

| Item | Supported | Latest tested version | Notes |
|---|---|---|---|
| Operating systems | macOS (the latest release) and Linux | macOS 27.3.1 (26C91), Debian 13 in a container | macOS is the main platform |
| Architectures | arm64 | arm64 (aarch64) | Linux x86_64 and Intel Macs are not tested |
| `python3` for `dispatch/`, `locks/` and `proof/` | 3.9 or later | 3.13.18, also 3.9.6 on macOS | standard library only |
| Python for the render tool | 3.13 | 3.13.18 | exactly this minor version |
| `bash` | 3.2 or later | 5.2.37 (Linux), 3.2.57 (macOS) | |
| `git` | a current release | 2.54.0 (macOS), 2.39.5 (Linux) | |
| Claude Code CLI | a current release | 2.1.358 | see "Tested on" |
| Claude Desktop | not yet | not tested | |
| Versions of Foreman | the latest release | 0.1.0 | no other release receives fixes |

## Tested on

For version 0.1.0:

| Hardware | OS | Software | Libraries | What ran |
|---|---|---|---|---|
| Mac17,3, Apple M5, arm64 | macOS 27.3.1 (26C91) | Python 3.13.18 and 3.9.6, bash 3.2.57, git 2.54.0 | None. | the tests and the proof |
| The same Mac, Docker Desktop 4.103.0 (Engine 29.10.2), aarch64 | Debian GNU/Linux 13 in a container | Python 3.13.18, bash 5.2.37, git 2.39.5 | None. | the tests and the proof |
| Mac17,3, Apple M5, arm64 | macOS 27.3.1 (26C91) | Claude Code CLI 2.1.358, model claude-sonnet-5-5 | None. | one small task with one worker, installed into a project's `.claude` folder |

Claude Desktop was not tested with the installed method. An install into `$HOME/.claude` with a real
worker was not tested.

This is a preview. Interfaces may change in any release. [`CHANGELOG.md`](CHANGELOG.md) says what
changed.

## Response expectations

We maintain only the code we provide directly, and its ability to run with the latest patch release
of the programming languages listed under "Supported". Faults in other software are for its own
maintainers.

| Kind of report | What to expect |
|---|---|
| Vulnerability, high or critical | target of 7 days to fix |
| Vulnerability, medium | target of 15 days to fix |
| Vulnerability, low | target of 30 days to fix |
| Bug on a supported platform with steps to reproduce | read and answered as time allows |
| Question | answered when time allows. The documentation is the first resort |

These are targets from one maintainer. They are not commitments or a service level.

## What is declined

- Platforms and versions not listed above
- Features that send data off your machine or add telemetry
- Features outside the promise that a result is accepted only after its check has been run again
- Requests for help using the project in a way that breaks the rules of an organisation you belong to

## Retirement

If the project stops being maintained, the repository is archived with a notice. It is not deleted.
Published versions stay available under their licence.
