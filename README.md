# Vantiq Harness

Makes [Claude Code](https://claude.com/claude-code) verify what it builds on
Vantiq through **Vantiq VIA**, the platform's MCP server.

VIA lets Claude build straight into a namespace, and that is where the time goes:
VIA reports success, and what Claude built is still broken. The service does not
compile, or something fails later, somewhere else. This harness makes the
platform prove the work instead. It reads back each VAIL write as it happens, checks
compile state at the procedure *and* the service level, lints what is actually
deployed, checks that an assembly will install before anyone tries to, and
carries the recorded platform behaviours that explain why something that should
work does not.

**Python 3.10 or later, standard library only.** Apache-2.0. Runs from a checkout,
a release archive, or the copy it vendors into a project; there is nothing to
`pip install`.

## Why it exists

Almost every hour lost building on Vantiq with Claude Code and VIA has one shape:
**the write succeeds and something is broken somewhere else, or later.**

- A parameter added to a procedure on an interface-declaring service. The write
  succeeds and the procedure reads `vailErrors: null`. Every *other* procedure in
  that service stops compiling.
- A variable named `it`. Breaks the whole service, with every `vailErrors` clean.
- `SELECT ONE FROM llms` inside a package. Compiles clean, then fails at runtime,
  because the bare name resolves to a type in your package.
- `date()` instead of `toDate()`. Compiles, pushes, returns a String, and throws
  from a different procedure hours later.
- An MCP server inside an assembly. Saves and publishes clean; the install fails
  in the consumer's namespace, where the author cannot look.

From 1.45, VIA itself reminds Claude after a procedure write to check the
service's `vailErrors` and ask about runtime verification, so *telling* Claude
to check is no longer the hard part. What VIA does not do is perform the check,
lint anything, run anything, or know anything about what you are shipping. The
harness is that part, in three layers:

| | the question | where |
|---|---|---|
| compile truth | does what was just written compile, at both levels? | the hooks, `vq.py health` |
| runtime truth | does it do anything when called? | `vq.py push`, which calls a procedure in each service it touches |
| install truth | does this **assembly** install, and can it be configured, in a namespace you do not control? | `vq.py asset` |

## Start here

**You need** Python 3.10 or later, Claude Code, and Claude Code connected to
Vantiq VIA at `https://<your-vantiq-host>/mcp/io.vantiq.via.mcpServer`. Any scope
works: a project `.mcp.json`, or a connection added with `claude mcp add` at
local or user scope. The harness finds the connection where Claude Code does and
uses the same token for its read-back checks, so there is nothing else to
configure. On macOS and most Linux distributions the interpreter is `python3`;
use that wherever this README says `python`.

Get the harness once:

```bash
git clone <repository-url> vantiq-harness
```

Then, for each Vantiq project:

```bash
python vantiq-harness/vq.py init /path/to/my-vantiq-project
```

```bash
cd /path/to/my-vantiq-project
```

```bash
claude
```

`init` does three things:

1. **Vendors the harness** into the project's `tools/vharness`, so the project
   carries the version it was checked with.
2. **Writes a short `CLAUDE.md` section** that tells Claude the harness exists.
   Claude Code reads it on the first turn. The section sits between
   `<!-- vantiq-harness:begin -->` markers, so re-running `init` after an
   upgrade replaces it rather than stacking a second one, and an existing
   `CLAUDE.md` is appended to, never overwritten.
3. **Installs the hooks** described below, so every VAIL write Claude makes
   through VIA is read back and checked as it happens.

If it cannot find a VIA connection for the project at any scope, `init` says
where it looked. `--no-hooks` sets a project up without the hooks.

**Just want to look first?** [`NOTES.md`](NOTES.md) needs no install at all, and
`python vq.py check <project>` only reads.

### The hooks

`CLAUDE.md` asks Claude to verify its work. The hooks make it happen anyway.
`init` adds two to the project's `.claude/settings.local.json`:

| When | What happens |
|---|---|
| after every VIA `upsert`, `insert`, `update` or `delete` of VAIL | The source Claude sent is linted, the resource is read back, and so is its **service** - a procedure can read clean while its service has stopped compiling. A compile error goes straight back to Claude. A lint finding goes back as context Claude can weigh, not as an error, because a linter can be wrong and the compiler cannot. |
| at the end of a turn in which Claude wrote something | The session's writes, and their services, are read back again, in parallel - up to sixty reads within the time the hook is allowed, with any it could not reach reported as not checked. The session is not allowed to end while any of them fails to compile - at most twice, so an error Claude cannot fix never traps a session. A turn that wrote nothing since that check passed reads nothing. |

The hooks are **read-only**: they issue GETs and nothing else, and the
self-test fails if that ever changes. They read back through the same VIA
connection Claude wrote through, which matters when a folder has two. If a hook
cannot check - no connection, a rejected token, a timeout - it says so once and
never blocks.

To see what a hook received and answered - when it says nothing and you expected
it to say something - set `VQ_HOOKS_LOG` to a file. Each run appends a line: the
tool, what the hook answered, how long it took, and the shape of its input -
field names, types and lengths, never a value - so the file can go into a bug
report as it is.

**What they cost**, measured against test.vantiq.com on two days
(`maintainers/bench_hooks.py`): 1.1 s to 1.3 s after each VIA write, which is
mostly opening a connection to read the resource and its service; 0.13 s to
0.17 s at the end of a turn with nothing to check; and 1.2 s to 2.3 s at the end
of a turn that wrote something, for a session that has written one to twenty
procedures.

They go in `settings.local.json` rather than `settings.json` because the command
names this machine's Python by absolute path; that file is per developer, and
`init` adds it to `.gitignore` in a git project. Anything else in it is kept.
To switch the hooks off, set `VQ_HOOKS=off`, or remove them:

```bash
python vq.py hooks <project> off
```

## Commands

Run from the checkout as `python vq.py`, or inside a set-up project as
`python tools/vharness/vq.py`.

| Command | What it does | Writes to the namespace? |
|---|---|---|
| `init <project> [--no-hooks]` | Vendor the harness, write the `CLAUDE.md` section, install the hooks. | no |
| `check <project> [package] [--json]` | Lint the VAIL: the project's `src/procedures` if it has one, otherwise what is **deployed**. The package is discovered from the namespace when omitted. Says how much it linted, and exits 1 if that was nothing. | no |
| `health <project> [package] [--json]` | Compile state at procedure and service level, for every resource in the package. | no |
| `asset <asset or workspace> [--json]` | Lint an assembly in export form for what fails at install or configuration time. Needs no connection, so it runs in review and CI. | no |
| `ops <project> [package] [ReadModel ...]` | What an idle browser tab costs per day, and what runs on a schedule whether or not anyone is there. | no, but it **executes** the read models it measures: the ones you name, or the package's `get*` procedures |
| `push <project> <package> [--allow-drift]` | Push `src/procedures` through every gate: lint, interface drift, push with read-back, interface rebuild, `vailErrors` at both levels, then call a procedure in each touched service. Refuses to write if lint fails, or if a signature has drifted from the deployed interface unless `--allow-drift` is given. Each compile error is marked as new, changed by the push, or already there before it. | **yes** |
| `ui <project> [--house] [--json]` | Lint a hosted console. `--house` adds the one style rule. | no |
| `hooks <project> on\|off` | Install or remove the hooks on their own. | no |
| `selftest` | Run every assertion the harness carries. | no |
| `install <project>`, `package <dest>` | Vendor the files only, or make a standalone copy to hand to someone. | no |

Every command that talks to a namespace names the VIA connection it is using,
the namespace its token reads, and the platform build - all as the server
reports them, not as anything local claims - before it reads anything, because
reads and writes land in whatever namespace the token belongs to, and a result
from one build says little about another. The build comes from executing the
platform builtin `Context.buildInfo`, which returns it and changes nothing.

`ops` exits 1 if any read model it was asked to measure could not be called,
and says why; it gives no daily figure unless every one was measured.

`vq.py <command> -h` lists a command's arguments. With `--json`, `check`,
`health`, `asset` and `ui` print one JSON document and nothing else, with the
same exit status, for CI and other tools. The token is never in it. Every
document carries `schema`, the version of its shape: adding a field leaves it
alone, and renaming or removing one, or changing what one means, raises it.
Schema 1:

| Command | Fields | Each finding |
|---|---|---|
| `check` | `schema`, `command`, `package`, `source` (`tree` or `deployed`), `linted` (how many), `clean`, `findings`, `connection`, `namespace`, `build` | `resource`, `line`, `rule`, `note`, `message` |
| `health` | `schema`, `command`, `package`, `clean`, `errors` (compile errors by resource), `connection`, `namespace`, `build` | - |
| `asset` | `schema`, `command`, `checked` (assemblies), `clean`, `findings` | `asset`, `rule`, `note`, `message`, `snippet` |
| `ui` | `schema`, `command`, `linted` (files), `clean`, `findings` | `file`, `line`, `rule`, `note`, `message` |

`clean` means nothing was found. For `check` it also means something was
linted: with nothing to lint, `clean` is false and the exit status is 1. Read
`linted` and `checked` to see how much was looked at. `connection` names the VIA
connection - its name, scope, host and server, and the file it came from - and
never holds the token.

Projects built through VIA usually have **no local VAIL at all** - Claude writes
straight into the namespace - so `check` lints what is deployed by default.
Expect a handful of findings on a healthy project, not hundreds. **If you get
hundreds, that is a bug in this tool, not a verdict on your namespace**: please
open an issue.

## `NOTES.md` and `learnings/`

[`NOTES.md`](NOTES.md) indexes every recorded platform behaviour by id, says
which ones a check enforces, which are conventions no check can see, which are
about operating the platform rather than building on it, and which nobody has
triaged yet - honestly, rather than implying coverage. It is the
highest value per minute in the repository and costs one browser tab: most of
what it records is not something a linter can catch.

Every id resolves to an entry in [`learnings/`](learnings/), where its evidence
is: the platform's error text, or the failing code beside the fixed code. The
entries come from Vantiq's flagship demo builds, from developers who ran the
prompt in [`EXTRACT-LEARNINGS.md`](EXTRACT-LEARNINGS.md) over their own Claude
Code history, and from publishing reusable assets on 1.45. See
[`learnings/README.md`](learnings/README.md) for how to read an entry, and why
some never became rules.

A finding from a rule that a recorded learning earned carries that learning's
id, for example `[note SC-26]`. A few structural checks - a duplicated key in an
object literal, a declared name that does not match its file - come from no
single incident and cite none.

## How the rules are kept honest

**Every rule cites the incident that earned it.** A guard whose reason is not
written down gets deleted the first time it is inconvenient.

**A rule that cries wolf is worse than no rule.** Run against three namespaces
it had never seen, the first version of the linter produced 166 findings, and
every one was wrong: closures mistaken for the fall-through trap, an open
modifier list read as closed, a real function taken for a typo. Later, run over
seven demos' source trees, `check` reported 520 findings and 474 were its own
assumptions about directory layout. Each of those false positives is now a
self-test case asserting silence.

**Rules are swept against code nobody wrote for them.** Three contributed
learnings did not survive that step, and each disproof is recorded in
`vantiq_harness/lint.py` beside the rule it would have been, so nobody adds it
back. When a platform release moves a behaviour, the sweep is what finds it: on
1.45, a rule that said a packaged rule's topic binding "stops matching" flagged a
working, shipped asset, and was narrowed to the input it is actually true for.

**Every check is proven to fire.** The self-test drives each rule both ways - on
the real failure, and on the near-miss it must stay quiet for. The hooks and the
`push` gates have also been run against their own defects, reintroduced one at
a time, to confirm a test fails for each.

## Security and privacy

- The hooks, `check`, `health` and `asset` only read, apart from the one
  builtin every connected command executes to name the build,
  `Context.buildInfo`, which changes nothing. `ops` executes the read-model
  procedures it measures. `push` is the one command that writes, and it says so
  before it does.
- The harness uses only the token already in Claude Code's MCP configuration for
  the project, sends it only to the Vantiq host that configuration names, and
  never prints it. It sends nothing anywhere else: no telemetry.
- `maintainers/mine_sessions.py`, which contributors use to draft learnings from
  their own transcripts, runs locally and redacts credentials in either base64
  alphabet. It cannot recognise a customer name; a reviewer re-reads every entry.

To report a vulnerability, see [`SECURITY.md`](SECURITY.md).

## What it does not do

- It checks that what Claude writes **compiles** and, through `push`, that a
  service assembles. It does not check the runtime behaviour of your agents.
- The hooks never execute anything, because running a procedure can have side
  effects and a hook must not.
- Some writes cannot be read back, and the hooks say so rather than staying
  silent: a VIA update addressed by a query rather than a name, which could have
  changed anything; a `restoreFromSnapshot`, which changes resources without
  naming them; and a write to another namespace (below). Claude is told each
  was not checked, and the session's summary counts them. `check` and `health`
  still see what they changed.
- The hooks read back over REST, which reaches only the namespace the token
  belongs to. A VIA write that names a different namespace is reported to
  Claude as unchecked rather than read back in the wrong one, where a resource
  of the same name - an installed copy, say - would read clean (AR-F09).
- `asset` reads the export form on disk; it does not install anything. It proves
  that the things known to break an install are absent, not that the install
  works. The gate that would prove it - publish, install into a clean consumer
  namespace, call `healthCheck` - writes to two namespaces, one of which a person
  has to create. It is `maintainers/install_check.py`, which has not yet run
  against a real author and consumer pair, so it is not part of `vq.py`.
- `opscheck` measures. It does not tune; the levers are a judgement call.
- Of the 239 recorded behaviours, 104 have a check. The rest are conventions
  no static check can see, and operations knowledge - deploying, connecting,
  backing up - that nothing in a project shows. `NOTES.md` counts each.

**Verified, and not.** The self-test and the maintainer tests pass, and every
lint rule has been swept against 1,764 `.vail` files from seven demos and 230
from the 1.45 asset builds, as of 2026-10-25. The rules added since were swept
on 2026-11-01 against 2,123 `.vail` files and 293 exported rules, from the same
demos and thirteen asset folders, and each is added only because shipping code
never does what it flags. The original rule set ran clean against three live
namespaces it did not own.

On 2026-10-25, against a 1.45 pre-release namespace on test.vantiq.com, read
only:

- `check` read all 173 deployed procedures and reported them clean, and a
  defect injected into a copy of one fired its rule, so the clean result was not
  vacuous;
- `health` read compile state at procedure and service level;
- the hooks, run exactly as Claude Code runs them, read back a procedure and its
  service and confirmed the session clean at Stop, issuing GET requests only;
- not-found answered HTTP 400 with `io.vantiq.resource.not.found`, which is what
  `push` relies on (NR-33).

On 2026-10-26, on the same build (1.45.0-SNAPSHOT, commit 59dfc4d), `push` and
`ops` wrote to and executed a scratch package in the token's own namespace, which
was deleted afterwards and confirmed gone:

- a clean push passed every gate and executed the service it touched;
- a changed signature on a service with an explicit interface was refused by
  the drift gate with nothing written, and `--allow-drift` rebuilt the
  interface;
- a procedure that does not compile was accepted by the server with HTTP 200
  and still failed the push, at the `vailErrors` gate;
- `ops` timed a read model after warm-up and projected its day; with a read
  model that could not be called, it printed the server's reason, gave no daily
  figure, and exited 1.

The same day, the hooks ran inside real Claude Code sessions (the CLI,
headless) in a project set up by `init`, with Claude writing through VIA. The
first session found that they skipped the commonest VIA write - the script
alone, which the server names from its header - so a procedure that did not
compile went unreported. Fixed, and re-run: Claude wrote a procedure that did
not compile in exactly that form, and the hook told it so, with the line and
column, before its next step. The hooks' saved state held no credential.

On 2026-10-30, the checks above were re-run with the tools in `maintainers/`,
which anyone can run against their own namespace (see `CONTRIBUTING.md`):
`live_check.py` read-only and with `--write` - which also showed `health`
reading a broken procedure in no service, invisible to it before - and
`hook_trial.py` in a real session. All passed. `mutate.py` undoes each fix this
release made, on a copy; every one makes a test fail.

The 1.45 entries (`AR-`) are one pre-release build on one host, and several are
defects expected to change.

## Contributing

Contributions are welcome: a false positive, a rule, or a learning from your own
sessions. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) first. A rule is not finished
until it has run against code you did not write.

## License

Copyright 2026 Vantiq, Inc. Licensed under the Apache License, Version 2.0; see
[`LICENSE`](LICENSE) and [`NOTICE`](NOTICE). Every copy `init`, `install` and
`package` make carries both files, as section 4 of the license requires.
