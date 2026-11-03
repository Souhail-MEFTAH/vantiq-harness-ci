# The hooks

`CLAUDE.md` asks Claude to verify its work. The hooks make it happen anyway. `init`
adds two to the project's `.claude/settings.local.json`:

| When | What happens |
|---|---|
| After every VIA `upsert`, `insert`, `update` or `delete` of VAIL | The source Claude sent is linted, the resource is read back, and so is its **service**: a procedure can read clean while its service has stopped compiling. A compile error goes straight back to Claude. A lint finding goes back as context Claude can weigh, not as an error, because a linter can be wrong and the compiler cannot. |
| At the end of a turn in which Claude wrote something | The session's writes, and their services, are read back again, in parallel: up to sixty reads within the time the hook is allowed, with any it could not reach reported as not checked. The session is not allowed to end while any of them fails to compile, at most twice, so an error Claude cannot fix never traps a session. A turn that wrote nothing since that check passed reads nothing. |

## What they guarantee

- **They only read.** They issue GETs and nothing else, and the self-test fails if
  that ever changes.
- **They read through the connection Claude wrote through,** which matters when a
  folder has two.
- **They never block a session on their own failure.** If a hook cannot check - no
  connection, a rejected token, a timeout - it says so once and carries on.

## What the hooks cannot check

Some writes cannot be read back, and the hooks say so rather than staying silent.
Claude is told each was not checked, and the session's summary counts them. `check`
and `health` still see what they changed.

- **A VIA update addressed by a query** rather than a name, which could have changed
  anything.
- **A `restoreFromSnapshot`,** which changes resources without naming them.
- **A write to another namespace.** The hooks read back over REST, which reaches only
  the namespace the token belongs to. A VIA write that names a different namespace is
  reported as unchecked rather than read back in the wrong one, where a resource of
  the same name, an installed copy say, would read clean (AR-F09).

## Diagnosing them

To see what a hook received and answered, when it says nothing and you expected it
to say something, set `VQ_HOOKS_LOG` to a file. Each run appends a line: the tool,
what the hook answered, how long it took, and the shape of its input - field names,
types and lengths, never a value - so the file can go into a bug report as it is.

## What they cost

Measured against test.vantiq.com on two days (`maintainers/bench_hooks.py`):

| When | Time |
|---|---|
| After each VIA write, mostly opening a connection to read the resource and its service | 1.1 s to 1.3 s |
| At the end of a turn with nothing to check | 0.13 s to 0.17 s |
| At the end of a turn that wrote something, for a session that has written one to twenty procedures | 1.2 s to 2.3 s |

## Where they live, and switching them off

They go in `settings.local.json` rather than `settings.json` because the command
names this machine's Python by absolute path. That file is per developer, and `init`
adds it to `.gitignore` in a git project. Anything else in it is kept.

To switch them off, set `VQ_HOOKS=off`, or remove them:

```bash
python vq.py hooks <project> off
```
