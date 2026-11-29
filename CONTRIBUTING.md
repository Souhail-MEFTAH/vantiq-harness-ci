# Contributing to Vantiq Harness

Three kinds of contribution are worth the most, in this order:

1. **A false positive.** A finding the harness reported on code that works. A
   rule that cries wolf trains people to ignore the tool, so this is a bug of the
   first rank. Open an issue with the finding, the code, and evidence that the
   code works, such as it running.
2. **A learning.** Something the platform does that cost you time, with the
   evidence attached. See [Adding a learning](#adding-a-learning).
3. **A rule.** A check for a learning that can be detected statically. See
   [Adding a rule](#adding-a-rule).

## Development

Python 3.10 or later. The harness uses the standard library only, and so must
everything under `vantiq_harness/`, because that is what a project's vendored
copy runs.

```bash
python vq.py selftest
```

That runs every assertion the harness carries and is what CI runs first, on
Linux, macOS and Windows, on every supported Python version. The maintainer
tools and repository-wide checks are pytest tests; CI runs them, and so can you:

```bash
python -m pip install pytest
python -m pytest
```

| Path | What it is |
|---|---|
| `vq.py` | The entry point. It puts only the `vantiq_harness` package on the import path, so a vendored copy cannot shadow a project's own modules. |
| `vantiq_harness/` | Everything that ships into a project: the checks, the hooks, the client, and the self-test. |
| `maintainers/` | Tools for people working on the harness: `notes_index.py` regenerates `NOTES.md`, `mine_sessions.py` drafts learnings from a Claude Code history, and `claims_audit.py` writes a review of every learning's evidence. None of them ships into a project. |
| `tests/` | pytest: every self-test group, plus the maintainer tools and repository-wide checks. |
| `learnings/` | Only its `README.md` is in the repository. The recorded learnings, one file per source, were pooled inside the company and stay with the maintainers and Vantiq engineering: they are gitignored, and no copy of the harness carries them. |
| `docs/` | The reference the README links to: the hooks, the commands, and how the harness is verified. When you change what a command prints or a hook does, change these too. |

`NOTES.md` is generated, from the learnings, so only a maintainer who has them
can regenerate it. Never edit it by hand:

```bash
python maintainers/notes_index.py
```

That also writes `learnings/INDEX.md`, the full index, which stays beside the
learnings. CI has no learnings, so it can't tell whether `NOTES.md` is current;
it checks that `NOTES.md` lists only what the checks enforce, and that every id a
rule cites is in it. Tests that read the learnings run on a maintainer's machine.

## Adding a learning

Run the prompt in [`EXTRACT-LEARNINGS.md`](EXTRACT-LEARNINGS.md) over your own
Claude Code history, then send the file it produces to the maintainers. Don't
open a pull request with it or attach it to an issue: learnings stay inside
Vantiq, with the maintainers and engineering, and are never committed. A
maintainer adds it to their `learnings/`, where its entries show up in
`learnings/INDEX.md` as untriaged, which is the honest default: most learnings
are not checkable. Triage files each one in `POOLED_COVERAGE`
(`maintainers/notes_index.py`): the check that enforces it, `convention` for
what no check can see, or `operations` for running the platform rather than
building on it.

Before you send it, check two things:

- **Every entry carries evidence**: the platform's error text, or the failing
  code beside the fixed code. An entry its author could not point at is marked
  `unverified`, and that is fine; one that pretends otherwise is not.
- **It contains nothing private.** No customer names, no namespace names, no
  hostnames other than public Vantiq ones, and no credentials. The scrubber in
  `maintainers/mine_sessions.py` catches credentials and cannot recognise a
  customer, so a maintainer re-reads every entry before pooling it.

## Adding a rule

1. **Start from a recorded learning**, and cite its id in the rule: every
   `Finding` carries a `note=`, and the self-test fails for a rule that came from
   a learning and does not cite one.
2. **Write the docstring as the incident**: what failed, the error text, why it
   was hard to find. A guard whose reason is not written down gets deleted the
   first time it is inconvenient.
3. **Add self-test cases both ways**, in `vantiq_harness/selftest/case_rules.py`:
   one where the rule must fire, and the near-miss where it must stay quiet. The
   suite fails if any *other* rule fires on your cases, too. The self-test has
   one module per area; a new group goes in `GROUPS` in its `__init__.py`, and
   pytest and CI pick it up from there.
4. **Sweep it against code you did not write** before you commit it. An entry is
   one developer's afternoon; the sweep is everyone else's. Several learnings
   have been disproved at this step. When one is, record the disproof in
   `vantiq_harness/lint.py` beside where the rule would have been, so nobody
   adds it back.
5. **Prove it can fire.** Reintroduce the defect the rule exists for and confirm
   a test fails. A check that has never fired proves nothing.

## Checking against a real namespace

The self-test runs against fakes and a stand-in server, and passes things a
real platform does not: the hooks' first real session found a write shape no
fake had sent. Before a change to the client, the hooks or `push` is merged,
run what touches it against a namespace set aside for testing:

| | What it does | Writes? |
|---|---|---|
| `python maintainers/live_check.py --project <folder>` | The connection, paging, the package filter, `check`/`health --json`, the hooks' read-back, not-found. | no |
| `... live_check.py --project <folder> --write [--expect-namespace NS] [--lock DIR]` | Also pushes a scratch package through every gate, runs `ops`, writes a procedure in no service, then deletes all of it and checks it is gone. | **yes**, a scratch package |
| `python maintainers/bench_hooks.py --project <folder>` | What each hook costs, as Claude Code runs it. The figures in `docs/hooks.md` come from this. | no |
| `python maintainers/hook_trial.py --project <folder> --write [--lock DIR]` | A real headless Claude Code session writes a procedure that does not compile; the hook must tell Claude. Needs the Claude Code CLI, signed in. | **yes**, one procedure |
| `python maintainers/probes.py --project <folder> --write [--only ID ...]` | Settles a learning nobody watched happen, by the smallest experiment that decides it, and says whether it holds on that build. | **yes**, a scratch package |
| `python maintainers/install_check.py --consumer <folder> --assembly A --catalog C --write [--publish --author <folder> --change-log T]` | Publishes an assembly, installs it in a consumer namespace, and requires every visible `healthCheck` to answer `healthy: true`. Refuses an author namespace. Not yet run against a real author and consumer pair. | **yes**, an install |

`<folder>` is a project whose Claude Code configuration holds the VIA connection.
`--lock` takes a directory as a lock first, for a namespace several people
share; the holder writes `owner.txt` in it, and a tool that has to wait says
whom for. The `live` workflow runs `live_check.py` by hand from GitHub, given
the secret `VANTIQ_TOKEN` and the variable `VANTIQ_HOST`.

`python maintainers/mutate.py` undoes each fix this release made, on a copy, and
requires a test to fail on every one; the `mutations` workflow runs it by hand.
When you fix something, add the fix to its catalogue: a test that passes with
the fix undone proves nothing. Every push checks that each entry still names
code that is there.

## Pull requests

- `python vq.py selftest` passes, and so do `python -m pytest`, `ruff check .`
  and `mypy` (the package is typed, the self-test aside; keep it so).
- `NOTES.md` is regenerated if the coverage map changed, by a maintainer who has
  the learnings. No learnings file is in the diff; they are gitignored.
- New behaviour has tests that fail without it.
- No credential, customer name or namespace name anywhere in the diff.

## License

Contributions are accepted under the Apache License, Version 2.0, the license of
this repository (see section 5 of [`LICENSE`](LICENSE)). By opening a pull
request you agree that your contribution is licensed that way.

## Code of conduct

This project follows the [Code of Conduct](CODE_OF_CONDUCT.md).
