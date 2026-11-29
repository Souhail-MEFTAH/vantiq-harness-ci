# Recorded learnings

**Only this file is in the repository.** The learnings were pooled inside the
company, so they stay with the harness's maintainers and Vantiq engineering:
the files below are gitignored, never committed, and no copy of the harness
carries them. Hand them over directly, never through the repository or an
issue. `../NOTES.md`, which ships, lists the entries a check enforces, under the
ids the rules cite. `INDEX.md`, which `maintainers/notes_index.py` writes here
beside the files, indexes them all.

On a maintainer's machine this folder holds every learning the harness knows,
one file per source, each entry under an id. Most files were produced
independently by running the prompt in `../EXTRACT-LEARNINGS.md` over one
developer's own Claude Code history. Nobody reconciled them; the shape is fixed
so they merge without anyone having to.

| File | Entries | Ids | Weighted toward |
|---|---|---|---|
| `VANTIQ-LEARNINGS-SC.md` | 48 | `SC-nn`, `SC-Ann` | VAIL semantics, service compile state, operating cost, consoles |
| `VANTIQ-LEARNINGS-DF.md` | 24 | `DF-nn` | defects found building an agentic application, and why each was hard to find |
| `VANTIQ-LEARNINGS-DM.md` | 62 | `DM-nn` | connectors, Python sources, k8s install and upgrade |
| `VANTIQ-LEARNINGS-NR.md` | 54 | `NR-nn` | VAIL semantics, REST and MCP shapes, GenAI flows |
| `VANTIQ-LEARNINGS-PS.md` | 24 | `PS-nn` | service interfaces, scheduled events, EDA wiring |
| `VANTIQ-LEARNINGS-NC.md` | 11 | `NC-nn` | VAIL grammar the bundled docs get wrong |
| `VANTIQ-LEARNINGS-AR.md` | 16 | `AR-Bnn`, `AR-Fnn`, `AR-Nnn`, `AR-Ann`, `AR-Snn` | assemblies, catalog install and configuration, MCP servers |

Three files were not produced that way, and each says so at the top:

- `SC` and `DF` are the platform notes and the defect log kept while building two
  of Vantiq's flagship demos, pooled with people's names, deployment names and
  credentials removed. Each entry is the original note under its id, not the
  field format below.
- `AR` was pooled from a test that published five reusable assets through a
  catalog on a 1.45 pre-release build. Its ids keep that test's own letters: `B`
  for its bugs, `F` for confirmed behaviour, `N`/`A` for a particular asset's
  notes, `S` for an asset standard that exists because of one of them.

Files are named for the id prefix their entries use rather than for their
author. That is deliberate: the people who wrote these agreed to pool them
inside the company, and that is as far as they go. If an author would rather be
credited, put the name back.

`INDEX.md` indexes all of them by id and says which are enforced, which are
convention, and which nobody has triaged; `../NOTES.md` carries the enforced
ones. Regenerate both with `python maintainers/notes_index.py` whenever a file
here changes. CI has no learnings, so it can't tell whether they're current:
regenerate before you commit.

## Reading an entry

`status: verified` means the author could point at the failure — the platform's
error text, or the failing code beside the fixed code. `unverified` means they
could not, and said so. Both are here on purpose: the prompt asks for the gap to
be stated rather than smoothed over, and each file ends with a `Gaps` section
that is worth reading before trusting the entries above it.

## Before you turn one into a rule

Read the evidence, not the title. Three entries, and part of a fourth, did not
survive that step, and each is recorded in `../vantiq_harness/lint.py` beside the rule it would
have been:

- **DM-03** (`->` never compiles) — the failing line also called a method that
  did not exist, from the same session; the arrow was never tested alone.
- **PS-05** (`state` is reserved) — 68 uses in shipping code across two demos.
- **DM-10** (`Concurrent.*` does not exist) — 11 uses in one demo; the entry's
  own fix line concedes it is version-dependent.
- **NC-02**, in part (`PRIVATE` fails like `PUBLIC`) — 820 uses in shipping
  code. The `PUBLIC` half was cleanly isolated and is a rule; the `PRIVATE` half
  was a guess.

Then test it against code you did not write. The self-test's collateral check
caught the first of those, a sweep over seven demos caught the rest, and neither
took long.

## Adding yours

Send `VANTIQ-LEARNINGS-<initials>.md` to the maintainers, never in a pull
request. A maintainer puts it in this folder, where its entries appear in
`INDEX.md` as untriaged until someone maps the id in `POOLED_COVERAGE`, which is
the honest default: most learnings are not checkable, and about a third of these
have been.

No customer names, no namespace names, no credentials, and the file named by
your initials. `maintainers/mine_sessions.py` redacts credentials and cannot
recognise a customer, so a maintainer re-reads every entry before pooling it.
