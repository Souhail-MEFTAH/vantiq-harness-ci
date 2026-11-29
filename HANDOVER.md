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

- **The NR-19 probe in `maintainers/probes.py`.** Every other probe ran on
  2026-11-11 and decided its entry ([docs/verification.md](docs/verification.md)).
  This one's rule recorded nothing within 20 s, so `topic-new-value` still
  rests on a session summary. Before running it again, have it read the rule's
  compile state, so that a rule that never fired is told apart from one that
  fired and failed.
- **`maintainers/install_check.py`.** Needs an author namespace and a consumer
  namespace connected to the same catalog. Run it once against such a pair
  before moving it into `vq.py asset`.

## Decisions

- **History.** The branch is the earlier history plus this release's
  commits, rewritten on 2026-11-29 so that no commit carries a learnings file.
  Every commit on it is authored with a personal address. Import the history
  as it is, rewrite those authors, or squash the release into one initial
  commit.
- **The learnings stay inside Vantiq.** They were pooled inside the company, so
  they are gitignored, no copy of the harness carries them, and `NOTES.md` ships
  only the 104 entries a check enforces. The maintainers keep the files: hand
  them to engineering directly, not through a repository. Two things to settle
  before any public release: `maintainers/notes_index.py` gives every id, the
  unenforced ones included, a short label (`POOLED_COVERAGE`, `CORRECTIONS`,
  `SAME_AS`), and `docs/verification.md` and `CHANGELOG.md` say what the probes
  found for a few unenforced entries. Decide whether those stay.
- **Licence.** Apache-2.0, copyright Vantiq, Inc., with a `NOTICE` file, as
  decided for this release. It needs Vantiq's legal sign-off.
- **Version.** `vantiq_harness/__init__.py` says `1.0.0.dev0`, the `CHANGELOG.md`
  section is `[Unreleased]`, and the README's status line says pre-release. Set all
  three when the release is cut, and add a CI badge once the repository's URL is
  final.
- **Support.** The README invites issues and says nothing about what support Vantiq
  offers. Say so in its status line if the answer is anything but best effort.
- **PyPI** is a non-goal for now: `NOTES.md` sits beside the
  package, not in it, and a vendored copy needs it.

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
