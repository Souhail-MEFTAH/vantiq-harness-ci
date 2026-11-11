# Vantiq Harness

Verification for [Claude Code](https://claude.com/claude-code) building on Vantiq
through **Vantiq VIA**, the platform's MCP server.

When Claude writes through VIA, a success means the write landed, not that the
work is sound. A procedure can save and not compile. One change can stop the rest
of its service compiling. An assembly can publish clean and then fail to install
in a namespace its author cannot see. The harness makes the platform prove the
work: it reads back what Claude writes as it happens, and tells Claude what broke
before Claude builds on it.

This is what Claude was told in a real session, right after VIA reported success:

```text
vantiq-harness: the VIA upsert reported success, and it does not compile.
  procedure com.vantiq.harness.scratch.hookTrialBroken3:
    - 'return' encountered when expecting a closing paren (')'). (line 3, column 0) [io.vantiq.vail.syntax.error]
  Fix this before building on it. Read back through VIA connection 'vantiq' (project scope) -> test.vantiq.com.
```

- **Status:** pre-release. See the [changelog](CHANGELOG.md).
- **Requires:** Python 3.10 or later, and Claude Code connected to VIA. Standard
  library only; there is nothing to `pip install`.
- **Tested on:** Python 3.10 to 3.14 on Linux, macOS and Windows. Live checks have
  run on Vantiq 1.45.0-SNAPSHOT, and not yet on a GA build
  ([details](docs/verification.md)).
- **License:** [Apache-2.0](LICENSE).

## What it catches

| What Claude writes | What you see | What actually happened | Caught by |
|---|---|---|---|
| A parameter added to a procedure on a service with an explicit interface | The write succeeds, and the procedure reads `vailErrors: null`. | Every *other* procedure in that service stops compiling. | the hooks, `health`, `push` |
| A variable named `it` | Every `vailErrors` is clean. | The whole service is broken. | the hooks, `check`, `push` |
| `SELECT ONE FROM llms` inside a package | It compiles clean. | It fails when it runs: the bare name resolves to a type in your package. | the hooks, `check`, `push` |
| `date("2026-08-12T06:00:00Z")` instead of `toDate(...)` | It compiles and pushes. | It returns a String, and a different procedure throws hours later. | the hooks, `check`, `push` |
| An MCP server inside an assembly | It saves and publishes clean. | The install fails in the consumer's namespace, where the author cannot look. | `asset` |

[`NOTES.md`](NOTES.md) records the rest, each with the evidence behind it.

## Quick start

You need Python 3.10 or later, and Claude Code connected to Vantiq VIA at
`https://<your-vantiq-host>/mcp/io.vantiq.via.mcpServer`. Any scope works: a project
`.mcp.json`, or a connection added with `claude mcp add`. The harness finds the
connection where Claude Code does and uses the same token, so there is nothing else
to configure.

```bash
git clone <repository-url> vantiq-harness
python vantiq-harness/vq.py init /path/to/my-project
cd /path/to/my-project
claude
```

On macOS and most Linux distributions the interpreter is `python3`; use that
wherever this page says `python`.

`init` does three things:

1. **Vendors the harness** into the project's `tools/vharness`, so the project
   carries the version it was checked with.
2. **Writes a short `CLAUDE.md` section** that tells Claude the harness exists. An
   existing `CLAUDE.md` is appended to, never overwritten.
3. **Installs the hooks**, so every VAIL write Claude makes through VIA is read back
   and checked. `--no-hooks` leaves them out.

If it cannot find a VIA connection for the project, it says where it looked. To
confirm the harness can see your namespace, without changing anything:

```bash
python tools/vharness/vq.py health .
```

**Just want to look first?** [`NOTES.md`](NOTES.md) needs no install at all, and
`python vq.py check <project>` only reads.

**To upgrade,** update your checkout and run `init` again. It replaces the vendored
copy and its own `CLAUDE.md` section, and keeps everything else.

**To remove it,** run `python vq.py hooks <project> off`, delete `tools/vharness`,
and delete the `CLAUDE.md` section between the `vantiq-harness` markers.

## How it works

From 1.45, VIA itself reminds Claude after a procedure write to check the service's
`vailErrors` and ask about runtime verification, so *telling* Claude to check is no
longer the hard part. VIA does not perform the check, lint anything, run anything,
or know what you are shipping. The harness is that part, in three layers:

| Layer | The question | Where |
|---|---|---|
| Compile truth | Does what was just written compile, at both levels? | the hooks, `vq.py health` |
| Runtime truth | Does it do anything when called? | `vq.py push`, which calls a procedure in each service it touches |
| Install truth | Does this **assembly** install, and can it be configured, in a namespace you do not control? | `vq.py asset` |

The **hooks** are what make this automatic. After each VIA write of VAIL, one lints
the source Claude sent and reads back the resource and its service; a compile error
goes straight back to Claude. At the end of a turn, the other reads the session's
writes back again and sends Claude back to work, at most twice, while one fails to
compile. They only ever read, they never block a session on their own failure, and
they cost about a second after each write and under 0.2 s on a turn with nothing to
check. See [the hooks](docs/hooks.md).

## Commands

Run from the checkout as `python vq.py`, or in a set-up project as
`python tools/vharness/vq.py`.

| Command | What it does | In the namespace |
|---|---|---|
| `init <project>` | Set a project up: vendor the harness, write the `CLAUDE.md` section, install the hooks. | nothing |
| `check <project> [package]` | Lint the VAIL: the project's `src/procedures` if it has one, otherwise what is deployed. | reads |
| `health <project> [package]` | Compile state of every resource in the package, at procedure and service level. | reads |
| `asset <path>` | Lint an assembly in export form for what fails at install time. Needs no connection, so it runs in review and CI. | nothing |
| `ui <project>` | Lint a hosted console. | nothing |
| `ops <project> [package] [ReadModel ...]` | What an idle browser tab costs per day, and what runs on a schedule. | **executes** the read models it measures |
| `push <project> <package>` | Push `src/procedures` through every gate: lint, interface drift, read-back, `vailErrors` at both levels, then a call into each touched service. | **writes** |
| `hooks <project> on\|off` | Install or remove the hooks on their own. | nothing |
| `selftest` | Run every assertion the harness carries. | nothing |
| `install <project>`, `package <dest>` | Vendor the files only, or make a standalone copy to hand to someone. | nothing |

`check`, `health`, `asset` and `ui` take `--json` for CI and other tools. Every
command that talks to a namespace first names the connection, the namespace and the
platform build, as the server reports them. The
[command reference](docs/commands.md) has every flag, exit status and JSON field.

Projects built through VIA usually have no local VAIL, so `check` lints what is
deployed by default. Expect a handful of findings on a healthy project. **If you get
hundreds, that is a bug in this tool, not a verdict on your namespace:** please open
an issue.

## Recorded platform behaviours

A finding names the rule, and the recorded learning that earned it:

```text
  getOrder.vail                                 :7     indented-return [note SC-A01]
      return inside an if block at procedure level; VAIL falls through it. Rewrite as if/else with one trailing return.
```

[`NOTES.md`](NOTES.md) indexes every recorded behaviour by id, and says what, if
anything, enforces it. Every id resolves to an entry in [`learnings/`](learnings/),
with its evidence: the platform's error text, or the failing code beside the fixed
code. The entries come from Vantiq's flagship demo builds, from developers who ran
[`EXTRACT-LEARNINGS.md`](EXTRACT-LEARNINGS.md) over their own Claude Code history,
and from publishing reusable assets on 1.45.

Of the 239 recorded behaviours, 104 have a check, 88 are conventions no static check
can see, and 45 are about operating the platform rather than building on it. Most of
what `NOTES.md` records is not something a linter can catch, so it is worth reading
in its own right.

## How it is verified

Rules cite the incidents that earned them. Each is tested on the real failure and on
the near-miss it must stay quiet for, and swept against some two thousand files of
shipping code it was not written for. Each fix is undone on a copy to prove a test
then fails. The hooks, `push` and `ops` have run against a real namespace, and the
hooks inside real Claude Code sessions. Learnings that nobody had watched happen
were settled there by experiment, and one turned out false.
[Verification](docs/verification.md) gives
the record, dated and by build, and says what has not been verified.

## Limitations

- **It checks that the work compiles and that a service assembles.** It does not
  check the runtime behaviour of your agents.
- **The hooks never execute anything,** because running a procedure can have side
  effects and a hook must not.
- **Some writes cannot be read back.** An update addressed by a query, a
  `restoreFromSnapshot` and a write to another namespace are each reported to Claude
  as not checked. See [what the hooks cannot check](docs/hooks.md#what-the-hooks-cannot-check).
- **`asset` does not install anything.** It proves that the things known to break an
  install are absent, not that the install works. The gate that would prove it,
  [`maintainers/install_check.py`](maintainers/install_check.py), writes to two
  namespaces and has not yet run against a real pair, so it is not part of `vq.py`.
- **`ops` measures; it does not tune.** The levers are a judgement call.
- **The 1.45 entries (`AR-`) are one pre-release build on one host,** and several are
  defects expected to change.

## Security and privacy

- `check`, `health` and the hooks only read, apart from the one builtin every
  connected command executes to name the build, `Context.buildInfo`, which changes
  nothing. `ops` executes the read models it measures. `push` is the one command that
  writes, and it says so before it does.
- The harness uses only the token already in Claude Code's MCP configuration for the
  project, sends it only to the Vantiq host that configuration names, and never
  prints it. It sends nothing anywhere else: no telemetry.

To report a vulnerability, and for what the harness guarantees about your credential,
see [`SECURITY.md`](SECURITY.md).

## Documentation

| Document | What it covers |
|---|---|
| [The hooks](docs/hooks.md) | What they do, what they cannot check, what they cost, how to diagnose or switch them off. |
| [Command reference](docs/commands.md) | Every command, flag and exit status, and the `--json` documents. |
| [Verification](docs/verification.md) | How the rules are kept honest, what has run against a real namespace, and what has not. |
| [`NOTES.md`](NOTES.md) | Every recorded platform behaviour, and what enforces it. |
| [`learnings/`](learnings/README.md) | The evidence behind each entry, and how to read one. |
| [`CHANGELOG.md`](CHANGELOG.md) | What changed. |

## Contributing

Contributions are welcome: a false positive, a rule, or a learning from your own
sessions. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) first. A rule is not finished
until it has run against code you did not write.

## License

Copyright 2026 Vantiq, Inc. Licensed under the Apache License, Version 2.0; see
[`LICENSE`](LICENSE) and [`NOTICE`](NOTICE). Every copy `init`, `install` and
`package` make carries both files, as section 4 of the license requires.
