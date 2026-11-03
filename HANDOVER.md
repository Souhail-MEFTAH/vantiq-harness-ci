# Hand-over: what is left before this repository is published

Everything here needs a decision or an access right this branch could not
have. Nothing in the code depends on it. Delete this file when the list is
empty.

## Placeholders

| Where | What goes there |
|---|---|
| `README.md`, the `git clone <repository-url>` line | The repository's final URL. |
| `.github/ISSUE_TEMPLATE/config.yml` | `contact_links`: one to `EXTRACT-LEARNINGS.md`, for proposing a learning, and one to `SECURITY.md`, for a vulnerability. Both need absolute URLs, so they wait for the final location. |
| `CODE_OF_CONDUCT.md`, the `<!-- Vantiq: add the enforcement contact ... -->` comment | The address conduct reports go to. |

A test (`tests/test_maintainers.py`) fails if a file carries one of these
placeholder forms and is not listed above.

## Repository settings

- **Private vulnerability reporting.** `SECURITY.md` tells reporters to use
  *Security → Report a vulnerability*; it has to be switched on.
- **Required checks.** Every job of the `ci` workflow, on the default branch.
- **The `live` workflow** needs a namespace set aside for it, the secret
  `VANTIQ_TOKEN` (an access token for that namespace) and the variable
  `VANTIQ_HOST`. Until then it cannot run; `maintainers/live_check.py` runs the
  same checks from a machine with a connection.
- **Dependabot** is configured (`.github/dependabot.yml`) for the Actions,
  which are pinned by commit.

## Not yet run against a real namespace

- **`maintainers/probes.py`.** Written and tested here, but the shared test
  namespace was held by another session's lock throughout, and the tool does
  not break a lock. Until it runs, DM-07 and PS-07 stay recorded as unverified
  conventions, the DF-08 probe of `replace("{", ...)` - a call one shipped
  asset makes - is undecided, and `date-call` stays limited to `date()` and
  `date("...")`, because what `date(x)` does with any other single argument is
  unobserved and undocumented (SC-A09).
- **`maintainers/install_check.py`.** Needs an author namespace and a consumer
  namespace connected to the same catalog. Run it once against such a pair
  before moving it into `vq.py asset`.

## Decisions

- **History.** The branch is the earlier history plus this release's
  commits. Twelve of the earlier commits are authored with a personal
  address. Import the history as it is, rewrite those authors, or squash the
  release into one initial commit.
- **Licence.** Apache-2.0, copyright Vantiq, Inc., with a `NOTICE` file, as
  decided for this release. It needs Vantiq's legal sign-off.
- **Version.** `vantiq_harness/__init__.py` says `1.0.0.dev0`, the `CHANGELOG.md`
  section is `[Unreleased]`, and the README's status line says pre-release. Set all
  three when the release is cut, and add a CI badge once the repository's URL is
  final.
- **Support.** The README invites issues and says nothing about what support Vantiq
  offers. Say so in its status line if the answer is anything but best effort.
- **PyPI** is a non-goal for now: `NOTES.md` and `learnings/` sit beside the
  package, not in it, and a vendored copy needs them.

## Before the first release is tagged

Run, and expect all of them to pass:

```bash
python vq.py selftest
python -m pytest
ruff check .
mypy
python maintainers/mutate.py
python maintainers/live_check.py --project <folder> --write --expect-namespace <namespace>
python maintainers/hook_trial.py --project <folder> --write
python maintainers/probes.py --project <folder> --write
```

The last three write to a namespace, a scratch package each, and delete what
they wrote; run them against one set aside for testing. See
`CONTRIBUTING.md`.
