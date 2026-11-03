# Command reference

Run from the checkout as `python vq.py`, or inside a set-up project as
`python tools/vharness/vq.py`. `vq.py <command> -h` lists a command's arguments.

## Commands

### `init`

```text
vq.py init <project> [--no-hooks]
```

Vendor the harness into the project's `tools/vharness`, write the `CLAUDE.md`
section, and install the hooks. `--no-hooks` leaves the hooks out. Run it again to
upgrade.

### `check`

```text
vq.py check <project> [package] [--json]
```

Lint the VAIL: the project's `src/procedures` if it has one, otherwise what is
**deployed**. The package is discovered from the namespace when omitted. Says how
much it linted, and exits 1 if that was nothing. Reads only.

### `health`

```text
vq.py health <project> [package] [--json]
```

Compile state at procedure and service level, for every resource in the package.
Reads only.

### `asset`

```text
vq.py asset <asset or workspace> [--json]
```

Lint an assembly in export form for what fails at install or configuration time.
Needs no connection, so it runs in review and CI.

### `ui`

```text
vq.py ui <project> [--house] [--json]
```

Lint a hosted console. `--house` adds the one style rule. Needs no connection.

### `ops`

```text
vq.py ops <project> [package] [ReadModel ...]
```

What an idle browser tab costs per day, and what runs on a schedule whether or not
anyone is there. **It executes the read models it measures:** the ones you name, or
the package's `get*` procedures.

### `push`

```text
vq.py push <project> <package> [--allow-drift]
```

**The one command that writes.** Pushes `src/procedures` through every gate: lint,
interface drift, push with read-back, interface rebuild, `vailErrors` at both levels,
then a call to a procedure in each touched service. It refuses to write if lint
fails, or if a signature has drifted from the deployed interface unless
`--allow-drift` is given. Each compile error is marked as new, changed by the push,
or already there before it.

### `hooks`

```text
vq.py hooks <project> on|off
```

Install or remove the hooks on their own. See [the hooks](hooks.md).

### `selftest`

```text
vq.py selftest
```

Run every assertion the harness carries. Needs no connection.

### `install`

```text
vq.py install <project>
```

Vendor the files only, with no `CLAUDE.md` section and no hooks.

### `package`

```text
vq.py package <dest>
```

Make a standalone copy to hand to someone, with this documentation.

### `hook`

```text
vq.py hook post-tool-use|stop
```

What the installed hooks run. Claude Code calls it; you do not need to.

## Which namespace, and which build

Every command that talks to a namespace names the VIA connection it is using, the
namespace its token reads, and the platform build, all as the server reports them
and not as anything local claims, before it reads anything. Reads and writes land in
whatever namespace the token belongs to, and a result from one build says little
about another. The build comes from executing the platform builtin
`Context.buildInfo`, which returns it and changes nothing.

## Exit status

| Status | Meaning |
|---|---|
| 0 | Nothing was found, or the command did what it was asked. |
| 1 | The command found something or could not do its job. See below. |
| 2 | The command line was wrong. |

- `check` exits 1 on any finding, and when there was nothing to lint: "clean" about
  nothing is not clean.
- `health` exits 1 if anything does not compile.
- `asset` and `ui` exit 1 on any finding.
- `push` exits 1 if any gate fails.
- `ops` exits 1 if any read model it was asked to measure could not be called, and
  says why. It gives no daily figure unless every one was measured.

## JSON output

With `--json`, `check`, `health`, `asset` and `ui` print one JSON document and
nothing else, with the same exit status, for CI and other tools. The token is never
in it. Every document carries `schema`, the version of its shape: adding a field
leaves it alone, and renaming or removing one, or changing what one means, raises it.

Schema 1:

| Command | Fields | Each finding |
|---|---|---|
| `check` | `schema`, `command`, `package`, `source` (`tree` or `deployed`), `linted` (how many), `clean`, `findings`, `connection`, `namespace`, `build` | `resource`, `line`, `rule`, `note`, `message` |
| `health` | `schema`, `command`, `package`, `clean`, `errors` (compile errors by resource), `connection`, `namespace`, `build` | - |
| `asset` | `schema`, `command`, `checked` (assemblies), `clean`, `findings` | `asset`, `rule`, `note`, `message`, `snippet` |
| `ui` | `schema`, `command`, `linted` (files), `clean`, `findings` | `file`, `line`, `rule`, `note`, `message` |

`clean` means nothing was found. For `check` it also means something was linted: with
nothing to lint, `clean` is false and the exit status is 1. Read `linted` and
`checked` to see how much was looked at. `connection` names the VIA connection - its
name, scope, host and server, and the file it came from - and never holds the token.

## Reading the findings

A finding from a rule that a recorded learning earned carries that learning's id, for
example `[note SC-26]`; look it up in [`NOTES.md`](../NOTES.md). A few structural
checks, such as a duplicated key in an object literal or a declared name that does
not match its file, come from no single incident and cite none.
