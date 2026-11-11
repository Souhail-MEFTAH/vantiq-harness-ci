# How the harness is verified

What is claimed about the harness, what backs each claim, and what has not been
checked. To reproduce any of it, see
[checking against a real namespace](../CONTRIBUTING.md#checking-against-a-real-namespace).

## How the rules are kept honest

**Rules cite the incidents that earned them.** A guard whose reason is not written
down gets deleted the first time it is inconvenient. A few structural checks, such as
a duplicated key in an object literal, come from no single incident and cite none.

**A rule that cries wolf is worse than no rule.** Run against three namespaces it had
never seen, the first version of the linter produced 166 findings, and every one was
wrong: closures mistaken for the fall-through trap, an open modifier list read as
closed, a real function taken for a typo. Later, run over seven demos' source trees,
`check` reported 520 findings and 474 were its own assumptions about directory layout.
Each of those false positives is now a self-test case asserting silence.

**Rules are swept against code nobody wrote for them.** Three contributed learnings
did not survive that step, and each disproof is recorded in `vantiq_harness/lint.py`
beside the rule it would have been, so nobody adds it back. When a platform release
moves a behaviour, the sweep is what finds it: on 1.45, a rule that said a packaged
rule's topic binding "stops matching" flagged a working, shipped asset, and was
narrowed to the input it is actually true for.

**Every check is proven to fire.** The self-test drives each rule both ways: on the
real failure, and on the near-miss it must stay quiet for. `maintainers/mutate.py`
undoes each fix this release made, on a copy, and requires a test to fail.

## On every change

The self-test, pytest, `ruff` and `mypy` run in CI, on Linux, macOS and Windows across
Python 3.10 to 3.14, with a repository-wide credential scan and checks that `NOTES.md`
is current, that every GitHub Action is pinned by commit, and that each mutation still
names code that is there.

## Sweeps

Every lint rule has been swept against 1,764 `.vail` files from seven demos and 230
from the 1.45 asset builds, as of 2026-10-25. The rules added since were swept on
2026-11-01 against 2,123 `.vail` files and 293 exported rules, from the same demos and
thirteen asset folders, and each was added only because shipping code never does what
it flags. The original rule set ran clean against three live namespaces it did not own.

## Against a real namespace

All of this ran on test.vantiq.com, on a 1.45 pre-release.

**2026-10-25, read only:**

- `check` read all 173 deployed procedures and reported them clean, and a defect
  injected into a copy of one fired its rule, so the clean result was not vacuous;
- `health` read compile state at procedure and service level;
- the hooks, run exactly as Claude Code runs them, read back a procedure and its
  service and confirmed the session clean at Stop, issuing GET requests only;
- not-found answered HTTP 400 with `io.vantiq.resource.not.found`, which is what
  `push` relies on (NR-33).

**2026-10-26, 1.45.0-SNAPSHOT, commit 59dfc4d.** `push` and `ops` wrote to and executed
a scratch package in the token's own namespace, which was deleted afterwards and
confirmed gone:

- a clean push passed every gate and executed the service it touched;
- a changed signature on a service with an explicit interface was refused by the drift
  gate with nothing written, and `--allow-drift` rebuilt the interface;
- a procedure that does not compile was accepted by the server with HTTP 200 and still
  failed the push, at the `vailErrors` gate;
- `ops` timed a read model after warm-up and projected its day; with a read model that
  could not be called, it printed the server's reason, gave no daily figure, and
  exited 1.

**The same day, in real Claude Code sessions** (the CLI, headless), in a project set up
by `init`, with Claude writing through VIA. The first session found that the hooks
skipped the commonest VIA write, the script alone, which the server names from its
header, so a procedure that did not compile went unreported. Fixed, and re-run: Claude
wrote a procedure that did not compile in exactly that form, and the hook told it so,
with the line and column, before its next step. The hooks' saved state held no
credential.

**2026-10-30.** The checks above were re-run with the tools in `maintainers/`, which
anyone can run against their own namespace: `live_check.py` read-only and with
`--write`, which also showed `health` reading a broken procedure in no service,
invisible to it before, and `hook_trial.py` in a real session. All passed.

**2026-11-11, 1.45.0-SNAPSHOT, commit df21f4c.** `maintainers/probes.py` settled
learnings that nobody had watched happen, each by the smallest experiment that
decides it, in a scratch package that was deleted afterwards and confirmed empty:

- DM-07 is disproved: with `x` null, `x == null || x.trim()` and
  `x != null && x.trim()` both stopped before `x.trim()`;
- PS-07 holds in part: `sleep()` does not compile, but `array.remove(0)` is not
  rejected. It runs and removes nothing;
- SC-A09 holds for every single argument: a string, literal or variable, came back
  the String, a date came back a `java.lang.Class`, and `date()` came back null,
  against a `toDate()` control that gave a date. `date-call` now flags all of them;
- PS-03, DF-02, PS-01 and DF-08 hold as recorded: a bare `random()` throws when it
  runs, a `?:` in a WHERE saves clean and fails generation when called, a dotted
  rule name is a parse error, and `replace()` reads its first argument as a regex,
  so `replace("{", ...)` throws.

## Not yet verified

- **A GA build.** Every result above is on a 1.45 pre-release. The probes ran on
  commit df21f4c, a newer build than the other checks ran on, and those have not been
  re-run on it.
- **The `AR-` entries** are one pre-release build on one host, and several are defects
  expected to change.
- **`maintainers/install_check.py`,** the publish, install and `healthCheck` gate, has
  only run against a fake server. It needs an author and a consumer namespace connected
  to the same catalog.
- **NR-19,** which `topic-new-value` enforces. Its probe's rule recorded nothing within
  20 s, so whether a topic event carries `newValue` is still unobserved.
- **The runtime behaviour of your agents.** The harness does not check it.
