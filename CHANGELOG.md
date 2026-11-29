# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased] - first Vantiq release

The harness moves from a field-notes repository to an official Vantiq
distribution.

### Added

- **Install truth.** `vq.py asset` lints a reusable asset - an assembly in
  export form - for what fails at install or configuration time, in a namespace
  the author cannot look inside: an MCP server inside an assembly, a Secret
  mapped straight at a source credential, generated resources listed by hand,
  missing `healthCheck`, and more. Needs no connection, so it runs in CI.
- Three lint rules for traps that compile clean and fail at runtime on 1.45:
  unqualified system resource names inside a package, `null` fields written into
  an MCP server definition, and nested private procedure calls.
- Every learning is triaged. Two that nobody watched happen were settled by
  `maintainers/probes.py`: DM-07 is disproved, because `||` and `&&` both
  short-circuit, and PS-07 holds in part, because `array.remove(0)` is not
  rejected but removes nothing. Each was
  checked against 2,123 `.vail` files and 293 exported rules from the demos and
  assets, and a check was added only where shipping code never does what it
  flags:
  - lint: `rule-name-dot`, a rule named `Service.handler`, which will not save
    (PS-01); `topic-new-value`, `event.newValue` in a topic-triggered rule,
    which reads null (NR-19); `where-ternary`, a `?:` in a WHERE clause, which
    stops a service procedure generating with no error anywhere (DF-02); and
    `missing-builtin` now knows `Object.keys()` (SC-A18) and a bare `random()`,
    which throws when it runs (PS-03).
  - the client refuses a Secret written under `value` (NR-29), a type `role`
    other than `standard` or `schema`, and an index whose `keys` is a map, which
    the server accepts and which then indexes nothing useful (SC-A05). It now
    checks a PUT body as it does a POST.
  - `NOTES.md` gains an **Operations** section: 45 entries about deploying,
    connecting, backing up and the tools around the platform, which were
    neither checks nor conventions.
- `maintainers/probes.py` settles a learning nobody watched happen, by the
  smallest experiment that decides it, in a scratch package it deletes. It
  carries probes for DM-07, PS-07, PS-03, DF-02, DF-08, PS-01, NR-19 and SC-A09.
  Its first run decided every one but NR-19, and left nothing behind.
- `maintainers/install_check.py`: publish an assembly, install it in a consumer
  namespace, and require every visible `healthCheck` to answer
  `healthy: true`. It refuses an author namespace, and a platform whose install
  or publish signature has changed from the one it was written against. Tested
  against a fake server only so far.
- Tests for `push`, the one command that writes, which had none; tests for the
  maintainer tools; CI on Linux, macOS and Windows across every supported Python
  version, plus a repository-wide credential scan and a check that `NOTES.md` is
  current.
- `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, issue and pull request
  templates, `.editorconfig`, and `vq.py --version`.
- `--json` on `check`, `health`, `asset` and `ui`: one JSON document, with the
  same exit status, for CI and other tools. Each carries `schema`, the version
  of its shape, and `docs/commands.md` lists every field; a test holds the two
  together.
- `vq.py <command> -h`. The command line is built on `argparse`; flags were
  parsed by hand, and an unknown one was refused by `push`, ignored by `ui`.
- `check` says how much it linted, and exits 1 when that was nothing: a
  package with no procedures was reported "clean".
- `VQ_HOOKS_LOG=<file>`: a line per hook run - the tool, what the hook
  answered, and the shape of its input, never a value.
- Type hints on the whole package, the self-test aside, checked by mypy in CI.
- `push` marks each compile error as new, changed by the push, or already there
  before it, and names those it fixed. One broken procedure anywhere in the
  package failed every push, with no way to tell it from one the push made.
- `maintainers/claims_audit.py`: every learning with its evidence status, the
  versions it names, whether it reports a platform defect, what enforces it and
  who else saw it, ordered for an engineering review.
- Tools that check the harness against a real namespace, so the evidence in
  this release can be reproduced: `live_check.py` (read-only, or `--write` to a
  scratch package it deletes), `bench_hooks.py` (what the hooks cost), and
  `hook_trial.py` (a real Claude Code session). `mutate.py` undoes each fix on
  a copy and requires a test to fail; every push checks its entries are
  current. `live` and `mutations` workflows run them by hand.

### Changed

- **The learnings stay inside Vantiq.** They were pooled inside the company,
  and earlier versions carried them in the repository and in every copy of the
  harness. Now they are gitignored and kept by the maintainers and Vantiq
  engineering; `install` and `package` leave them out, and an upgrade removes
  the copy an older version put in a project. `NOTES.md` lists only the 104
  entries a check enforces, under the ids the rules cite, and the full index is
  generated beside the learnings, for the maintainers. A learning is sent to
  the maintainers instead of being opened as a pull request. Tests that read
  the learnings skip without them, as in CI; new ones check that `NOTES.md`
  carries only what the checks enforce and that no learnings file is tracked.
- **Documentation:** the README is now what a new reader needs, in the order they
  need it, with real output. The reference moved to `docs/`: the hooks, the
  commands and their `--json` documents, and how the harness is verified. A
  `package` copy carries them. Tests hold the links, the command tables, the
  README's counts and its quoted hook message to what is true. It reads as plain
  speech now, in whole sentences, and says what each failure looks like when it
  happens; what it claims did not change.
- **License:** Apache-2.0, copyright Vantiq, Inc., with a `NOTICE` file. Every
  copy the harness makes carries both.
- **Layout:** the modules live in the `vantiq_harness` package, and a vendored
  copy exposes only that one importable name. The flat layout put twelve generic
  module names - `client.py`, `lint.py`, `hooks.py` - on a project's import path.
  `init` removes what an older flat copy left behind, and recognises hooks it
  installed in the old form, so an upgrade replaces them instead of running both.
- The installed hooks run as `vq.py hook post-tool-use|stop`.
- Supported Python is 3.10 and later, which is what CI tests, through 3.14. The
  documentation previously claimed 3.6, which nothing tested; 3.9 reached end of
  life in October 2025.
- The workflows pin each GitHub Action by commit rather than by tag, which can
  be moved to other code, and Dependabot proposes the updates.
- `rule-topic-package` is narrowed by the 1.45 evidence. A packaged rule binding
  `/topics/<name>` binds `/<package>/<name>`, which is correct when the tree
  publishes there or names that path for consumers. A dotted topic
  (`/topics/io.vantiq/...`), a service event and a source's events are never
  moved. Each of those flagged a working, shipped asset before.
- `ruff` enforces its standard rule set in CI, not errors only.
- Maintainer tools moved to `maintainers/`; `NOTES.md` is generated from
  `learnings/` alone.
- The index of learnings gains a **Corrections** section for the four entries whose titles
  claim more than the evidence bore out, and a **Recorded more than once**
  section grouping the findings that several sources reached independently.
  DM-03 was listed as an untriaged learning although the harness had recorded
  its disproof.

- **The hooks cost less time.** Measured against test.vantiq.com:
  - Stop at the end of a turn with nothing new since its last passing check:
    16.4 s for a session that had written twenty procedures, now 0.16 s. It
    reads only when something was written since that check.
  - Stop at the end of a turn that wrote something: 16.4 s for twenty
    procedures, now 2 s. It reads in parallel, and up to sixty reads, not
    twenty.
  - after each VIA write: 1.8 s, now 1.1 s. The resource and its service are
    read at the same time.
  - a quiet turn: 0.26 s, now 0.13 s. The hooks skip the command line, and
    import no network module until they have something to read.
- The client keeps its connections open. A new HTTPS connection was most of
  every request: 840 ms a GET against test.vantiq.com, 280 ms over a kept one.
  A read on a connection the server has closed is sent again; a write never
  is. A configured proxy is used exactly as before.
- `push` writes every procedure, then proves every write with one paged read:
  about half the requests of reading each back after its write.
- `ops` timings no longer include opening a connection for every call, which a
  screen polling the platform does not pay either. Earlier figures were high by
  roughly 0.4 s a call.

### Fixed

- A `package` copy, the one made to hand to someone without git, had dead links:
  the README sends its reader to the changelog, `CONTRIBUTING.md` and
  `EXTRACT-LEARNINGS.md`, and the copy carried none of them. It does now, with the
  code of conduct `CONTRIBUTING.md` links to. The self-test said a copy carried
  what its README links to, and checked four named files; it now follows every
  link in every document of a copy.
- `date-call` reported `date("...")` twice, because blanking the string made it
  look like an empty `date()` as well, and fired on an example in a comment. It
  now flags any single argument, not only a string literal: probed, none came
  back a date (SC-A09). It counts
  arguments so that a comma or a bracket inside a string or a nested call cannot
  hide one: `date("August 12, 2026")` went unreported.
- `NOTES.md` escaped a `|` only in titles. One in any other cell, such as the
  `||` DM-07's correction quotes, split the table row.
- Piped on Windows, output is cp1252, and a command printing server text
  outside it - a compile error quoting a `✓` - crashed with UnicodeEncodeError.
  Such characters are written as escapes.
- The self-test read the real `~/.claude.json`: the tests of `init` and the
  hooks saw the developer's own VIA servers, and CI none. Every group now runs
  with an empty home folder.
- The hooks named each write's record by time and process. On Windows before
  Python 3.13 the clock moves every 15.6 ms, so two writes one process recorded
  in the same tick took the same name, the second replaced the first, and a
  write dropped out of Stop's check. A count within the process now keeps them
  apart. CI found it, on Windows with Python 3.10.
- `vq.py ops` on a namespace with no application package went on with none,
  and crashed with a TypeError; it now says so, as `check` and `health` do.
  Found by type-checking `cli.py`.
- Found by type-checking, and each now refused with a clear message: `init`
  crashed when `.claude/settings.local.json` held valid JSON that was not an
  object; a client given a token without its server failed later, on
  `None + str`; and a server address with no host failed inside http.client.

- `health`, `check`, push's compile gate and the namespace guard read at most
  the first 2,000 procedures, 500 services and rules, and 500 types of the whole
  namespace, then filtered to the package. In a larger namespace, part of the
  package was never read and the answer was still "clean". They now read every
  row, in pages, filtered to the package on the server.
- The same reads filtered procedures on `serviceName`, so a procedure in no
  service - which carries its full name in `name` - was never read, and a
  broken one was invisible. And `com.acme` matched `com.acmecorp`.
- `check` fetched each procedure's body with its own request: 48 s for a
  215-procedure package, now 4 s.
- A VAIL write the PostToolUse hook could not tie to a resource - an update
  addressed by a query - was skipped in silence, as the script-only writes had
  been. Claude is now told it was not checked, and so it is after a
  `restoreFromSnapshot`, which the hooks now watch; Stop's summary counts both.
- Stop, cut short by its cap, left out the newest writes - the likeliest to be
  broken - and the same ones at every turn. It reads newest first.

- `push` counted a rejected token (401, 403) as proof that a service assembled.
- `push` counted a missing procedure as proof that a service assembled: Vantiq
  answers not-found with HTTP 400, and only 404 was treated as not-found.
- `push` printed a refused interface rebuild and still exited 0.
- `push` crashed with a traceback when the project had no `src/procedures`.
- The command line reported any `TypeError` raised inside a command - a bug - as
  "wrong arguments".
- One self-test group that raised aborted the whole run, hiding every result
  after it.
- `mine_sessions.py` redacted Vantiq tokens in the URL-safe base64 alphabet only,
  and passed a standard-alphabet token through.
- `mutate.py` counted every mutation of a maintainer tool as caught: on the
  mutated copy, the test that checks each entry's code is present failed
  first, and pytest stopped there. It is now left out of those runs.
- `where-method-call` reported an assignment to a variable named `where` as a
  method call inside a WHERE clause.
- The Stop hook reported its reads as writes: one procedure written read back
  as "2 VIA write(s)", the procedure and its service. Found running against a
  live namespace.
- A VIA write that named another namespace was read back in the token's own
  namespace, over REST, where a resource of the same name - an installed copy -
  could read clean while the write itself was broken. Such a write is now
  reported to Claude as unchecked, and Stop says how many there were (AR-F09).
  Found running against a live namespace, whose token read the consumer
  namespace of an author/consumer pair.
- Commands that talk to a namespace now name it, and the platform build, as the
  server reports them, beside the connection. The build comes from the builtin
  `Context.buildInfo`; a server that will not say gets "could not be
  determined", not a guess.
- The PostToolUse hook skipped the commonest VIA write: the script alone,
  which the server names from its header. It looked for the name in the input
  and in the record VIA returned, and could not read the record, because VIA
  follows it with a text block of its own. A procedure that did not compile
  went unreported. Found in a real Claude Code session.
- The hooks took a procedure's package for its service when the procedure had
  none, and Stop then counted reading that missing service as a clean read.
- `ops` printed "could not be called" without the reason, and then projected a
  day's calls and payload from the read models that had answered - with none
  answering, a confident zero. It now prints the server's reason, gives no daily
  figure unless every read model was measured, and exits 1. Its header said
  "median of 3" while it took the median of five. Found running against a live
  namespace.
- `vq.py package` into the directory the harness runs from deleted its own
  package before copying it.
- `vq.py ui` skipped every file whose name contained `min.` - `admin.html`,
  `terminal.js` - meaning to skip minified bundles.
- The console linter's `source-token` rule recognised tokens in the URL-safe
  base64 alphabet only. The token shape is now defined once, in
  `vantiq_harness/credentials.py`, for it and the contributor scrubber.
- `push`'s drift gate told users to re-run with `allow_drift=True`, which the
  command line could not pass. It is now `--allow-drift`.
- `rule-topic-package` and `unimported-topic` matched the `package` line
  case-sensitively, so they never fired on exported trees, where the line is
  `PACKAGE`.

### Security

- `maintainers/mine_sessions.py` cut each excerpt to a width before scrubbing
  it, so a credential straddling a cut lost its shape and part of it reached
  the report in plain text - while the tool said the report was redacted.
  Excerpts are now scrubbed whole, before any cut. The tool's report path, from
  transcripts to the file a contributor forwards, is tested end to end.

- `SECURITY.md` states what the harness does with the credential it uses. The
  self-test checks that the hooks only issue GETs, never block a session on
  their own failure, and never print the token - and now also that they never
  write it to their session state.
