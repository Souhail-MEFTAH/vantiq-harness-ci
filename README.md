# Vantiq Harness

[![CI](https://github.com/Souhail-MEFTAH/vantiq-harness-ci/actions/workflows/ci.yml/badge.svg)](https://github.com/Souhail-MEFTAH/vantiq-harness-ci/actions/workflows/ci.yml)

The Vantiq Harness checks the work [Claude Code](https://claude.com/claude-code) does
when it builds on Vantiq through **Vantiq VIA**, the platform's MCP server.

When Claude writes through VIA, a success only means the write landed. It doesn't
mean the work is sound. A procedure can save and still not compile. One change can
stop the rest of its service compiling while the procedure you changed looks fine.
An assembly can publish cleanly and then fail to install in someone else's
namespace, where its author can't even look.

So the harness asks the platform. As Claude works, it reads back what Claude just
wrote, checks whether it really compiles, and tells Claude what broke before Claude
builds anything on top of it.

Here's what Claude was told in a real session, moments after VIA reported success:

```text
vantiq-harness: the VIA upsert reported success, and it does not compile.
  procedure com.vantiq.harness.scratch.hookTrialBroken3:
    - 'return' encountered when expecting a closing paren (')'). (line 3, column 0) [io.vantiq.vail.syntax.error]
  Fix this before building on it. Read back through VIA connection 'vantiq' (project scope) -> test.vantiq.com.
```

- **Status:** pre-release. The [changelog](CHANGELOG.md) says what has changed.
  Support is best effort, through
  [GitHub issues](https://github.com/Souhail-MEFTAH/vantiq-harness-ci/issues).
- **You'll need** Python 3.10 or later, and Claude Code connected to VIA. The harness
  uses only the standard library, so there's nothing to `pip install`.
- **Tested on** Python 3.10 to 3.14, on Linux, macOS and Windows. The live checks have
  run on Vantiq 1.45.0-SNAPSHOT, but not yet on a GA build
  ([details](docs/verification.md)).
- **License:** [Apache-2.0](LICENSE).

## What it catches

These are the kinds of mistakes it was built for. Every one of them happened on a
real project, and each one looked fine at the time:

- **A parameter added to a procedure** on a service with an explicit interface. The
  write succeeds, and the procedure itself reads `vailErrors: null`. Meanwhile every
  *other* procedure in that service has stopped compiling. The hooks, `health` and
  `push` all catch this.
- **A variable named `it`.** Every `vailErrors` comes back clean, and the whole
  service is broken anyway. The hooks, `check` and `push` catch it.
- **`SELECT ONE FROM llms` inside a package.** It compiles, then fails when it runs,
  because the bare name resolves to a type in your own package. The hooks, `check`
  and `push` catch it.
- **`date("2026-08-12T06:00:00Z")` where `toDate(...)` was meant.** It compiles and
  pushes, but it returns a String, and a different procedure throws hours later. The
  hooks, `check` and `push` catch it.
- **An MCP server inside an assembly.** It saves and publishes without a complaint,
  then the install fails in the consumer's namespace, where the author can't look.
  `asset` catches it.

Those are the headline cases. [`NOTES.md`](NOTES.md) lists every behaviour the
checks enforce.

## Quick start

You'll need Python 3.10 or later, and Claude Code connected to Vantiq VIA at
`https://<your-vantiq-host>/mcp/io.vantiq.via.mcpServer`. It doesn't matter how that
connection is set up: a project `.mcp.json` works, and so does one added with
`claude mcp add`. The harness finds the connection the same way Claude Code does and
uses the same token, so there's nothing else to configure.

```bash
git clone https://github.com/Souhail-MEFTAH/vantiq-harness-ci.git vantiq-harness
python vantiq-harness/vq.py init /path/to/my-project
cd /path/to/my-project
claude
```

On macOS and most Linux distributions the interpreter is called `python3`, so use
that wherever this page says `python`.

`init` sets the project up in three steps:

1. It copies the harness into the project's `tools/vharness`, so the project keeps
   the exact version it was checked with.
2. It adds a short section to `CLAUDE.md` that tells Claude the harness is there. If
   you already have a `CLAUDE.md`, the section goes at the end, and nothing of yours
   is overwritten.
3. It installs the hooks, so every VAIL write Claude makes through VIA is read back
   and checked. Pass `--no-hooks` if you'd rather leave them out.

If `init` can't find a VIA connection for the project, it tells you where it looked.
To make sure the harness can see your namespace, without changing anything, run:

```bash
python tools/vharness/vq.py health .
```

If you'd like to look around before you install anything, [`NOTES.md`](NOTES.md)
needs no install at all, and `python vq.py check <project>` only reads.

To upgrade, update your checkout and run `init` again. It replaces the copy in
`tools/vharness` and its own `CLAUDE.md` section, and leaves everything else alone.

To remove it, run `python vq.py hooks <project> off`, delete `tools/vharness`, and
delete the `CLAUDE.md` section between the `vantiq-harness` markers.

## How it works

Since 1.45, VIA itself reminds Claude to check the service's `vailErrors` after it
writes a procedure, and to ask about verifying it at runtime. So getting Claude to
*want* to check isn't the hard part any more. What VIA doesn't do is run the check,
lint anything, execute anything, or know what you're about to ship. That's the part
the harness does, at three levels:

| Layer | The question it answers | Where |
|---|---|---|
| Compile truth | Does what was just written compile, on its own and as part of its service? | the hooks, `vq.py health` |
| Runtime truth | Does it actually do anything when it's called? | `vq.py push`, which calls a procedure in each service it touches |
| Install truth | Will this **assembly** install, and can it be configured, in a namespace you don't control? | `vq.py asset` |

The hooks are what make it automatic. After each VIA write of VAIL, one hook lints
the source Claude sent and reads back both the resource and its service, and a
compile error goes straight back to Claude. At the end of a turn, the other hook
reads back everything the session wrote. If something still doesn't compile, it sends
Claude back to fix it, at most twice, so a problem Claude can't fix never traps the
session.

The hooks only ever read. If one can't do its job, say because there's no
connection, it says so and gets out of the way rather than blocking you. They add
about a second after each write, and under 0.2 s to a turn with nothing to check.
[The hooks](docs/hooks.md) has the details.

## Commands

Run them from your checkout as `python vq.py`, or from a set-up project as
`python tools/vharness/vq.py`.

| Command | What it does | In your namespace |
|---|---|---|
| `init <project>` | Sets a project up: copies the harness in, writes the `CLAUDE.md` section and installs the hooks. | nothing |
| `check <project> [package]` | Lints the VAIL: the project's `src/procedures` if it has one, otherwise what's deployed. | reads |
| `health <project> [package]` | Shows the compile state of every resource in the package, procedure by procedure and service by service. | reads |
| `asset <path>` | Lints an assembly in export form for the things that fail at install time. It needs no connection, so it can run in review and in CI. | nothing |
| `ui <project>` | Lints a hosted console. | nothing |
| `ops <project> [package] [ReadModel ...]` | Shows what an idle browser tab costs per day, and what runs on a schedule. | **executes** the read models it measures |
| `push <project> <package>` | Pushes `src/procedures` through every gate: lint, interface drift, read-back, `vailErrors` at both levels, then a call into each service it touched. | **writes** |
| `hooks <project> on\|off` | Installs or removes just the hooks. | nothing |
| `selftest` | Runs every assertion the harness carries. | nothing |
| `install <project>`, `package <dest>` | Copies the files in and nothing else, or makes a standalone copy to hand to someone. | nothing |

`check`, `health`, `asset` and `ui` take `--json`, for CI and other tools. Every
command that talks to a namespace starts by naming the connection, the namespace and
the platform build, as the server reports them, so you can see where a result came
from. The [command reference](docs/commands.md) covers every flag, exit status and
JSON field.

Projects built through VIA usually have no local VAIL, so by default `check` lints
what's deployed. On a healthy project, expect a handful of findings. **If you get
hundreds, that's a bug in the harness, not a verdict on your namespace,** and we'd
like to hear about it: please
[open an issue](https://github.com/Souhail-MEFTAH/vantiq-harness-ci/issues).

## Recorded platform behaviours

Every finding names the rule that raised it, and the recorded learning behind that
rule:

```text
  getOrder.vail                                 :7     indented-return [note SC-A01]
      return inside an if block at procedure level; VAIL falls through it. Rewrite as if/else with one trailing return.
```

[`NOTES.md`](NOTES.md) lists, by id, every behaviour a check enforces, and the
check that does. Behind each id is a recorded learning with its evidence: the
platform's own error text, or the failing code next to the fixed code. The
learnings come from Vantiq's flagship demo builds, from developers who ran
[`EXTRACT-LEARNINGS.md`](EXTRACT-LEARNINGS.md) over their own Claude Code history,
and from publishing reusable assets on 1.45. They were pooled inside the company,
so they stay with the harness's maintainers and Vantiq engineering, and don't
ship with it.

Of the 239 recorded behaviours, 104 have a check, 88 are conventions no static check
can see, and 45 are about operating the platform rather than building on it. In other
words, most of what's been learned about building on Vantiq isn't something a linter
could catch, which is why a clean check is where verifying starts, not where it ends.

## How it's verified

Every rule points to the incident that earned it. Each one is tested against the
real failure and against the near miss it has to stay quiet about, then run over some
two thousand files of shipping code it wasn't written for. To make sure the tests
have teeth, each fix is undone on a copy, and a test has to fail.

The hooks, `push` and `ops` have run against a real namespace, and the hooks have run
inside real Claude Code sessions. A few learnings had been written down without
anyone watching them happen. Those were settled on the platform by experiment, and
one turned out to be false. [Verification](docs/verification.md) has the dated
record, build by build, including what hasn't been verified yet.

## Limitations

- **It checks that the work compiles and that each service still assembles.** It
  doesn't check how your agents behave at runtime.
- **The hooks never execute anything,** because running a procedure can have side
  effects, and a hook mustn't have any.
- **Some writes can't be read back:** an update addressed by a query, a
  `restoreFromSnapshot`, and a write to another namespace. The hooks tell Claude each
  of those wasn't checked. See
  [what the hooks cannot check](docs/hooks.md#what-the-hooks-cannot-check).
- **`asset` doesn't install anything.** It shows that the things known to break an
  install aren't there, which isn't the same as showing the install works. The gate
  that would show it, `maintainers/install_check.py` in the repository, writes to two
  namespaces and hasn't yet run against a real pair, so it isn't part of `vq.py`.
- **`ops` measures; it doesn't tune.** Which levers to pull is a judgement call.
- **The 1.45 entries (`AR-`) come from one pre-release build on one host,** and
  several of them are defects that are expected to change.

## Security and privacy

- `check`, `health` and the hooks only read. The one exception is the builtin every
  connected command runs to find out the build, `Context.buildInfo`, which changes
  nothing. `ops` executes the read models it measures. `push` is the only command
  that writes, and it tells you before it does.
- The harness uses the token that's already in Claude Code's MCP configuration for
  the project. It sends that token only to the Vantiq host the configuration names,
  and never prints it. It doesn't send anything anywhere else: there's no telemetry.

To report a vulnerability, or to see exactly what the harness promises about your
credential, see [`SECURITY.md`](SECURITY.md).

## Documentation

| Document | What's in it |
|---|---|
| [The hooks](docs/hooks.md) | What they do and can't check, what they cost, and how to diagnose them or switch them off. |
| [Command reference](docs/commands.md) | Every command, flag and exit status, and the `--json` output. |
| [Verification](docs/verification.md) | How the rules are kept honest, what has run against a real namespace, and what hasn't. |
| [`NOTES.md`](NOTES.md) | Every platform behaviour the checks enforce, by the id a finding prints. |
| [`EXTRACT-LEARNINGS.md`](EXTRACT-LEARNINGS.md) | How to turn your own sessions into learnings, and where to send them. |
| [`CHANGELOG.md`](CHANGELOG.md) | What has changed. |

## Contributing

Contributions are welcome, whether it's a false positive you've hit, a new rule, or a
learning from your own sessions. Please read [`CONTRIBUTING.md`](CONTRIBUTING.md)
first. One thing worth knowing up front: a rule isn't finished until it has run
against code you didn't write.

## License

Copyright 2026 Vantiq, Inc. Licensed under the Apache License, Version 2.0; see
[`LICENSE`](LICENSE) and [`NOTICE`](NOTICE). Every copy that `init`, `install` and
`package` make carries both files, as section 4 of the license requires.
