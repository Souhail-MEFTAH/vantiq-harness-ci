# vantiq-harness

A harness for building on Vantiq with [Claude Code](https://claude.com/claude-code)
through **Vantiq VIA**, the platform's MCP server.

VIA lets Claude build straight into a namespace, and that is where the time goes:
VIA reports success, and what Claude built is still broken. The service does not
compile, or something fails later, somewhere else. This harness makes Claude check
its own work instead of trusting that response. It lints what is actually
deployed, confirms compile state at the procedure *and* the service level, has
Claude verify by calling what it built rather than by reading a status code, and
carries the platform behaviours that explain why something that should work does
not.

On 1.45, VIA itself started saying the first half of that. Every procedure
upsert comes back with a `responseNotes` reminder to read the service's
`vailErrors` and then stop and ask about runtime verification, so *telling*
Claude to check is no longer this harness's job. What VIA still does not do is
perform the check, lint anything, run anything, or know anything about the thing
you are shipping. So the harness is three layers, and only the first two were
ever about one procedure:

| | question | where |
|---|---|---|
| compile truth | does what was just written compile, at both levels? | `hooks.py`, `vq.py health` |
| runtime truth | does it do anything when called? | `vq.py push` smoke gate |
| **install truth** | does this **assembly** install, and can it be configured, in a namespace you do not control? | `vq.py asset` |

The third layer is the one partners ship through, and the failures there are not
VAIL syntax: an MCP server inside an assembly kills the install outright, a
Secret mapped straight at a source credential is rejected by the source, a plain
`select` of a configured resource shows the *author's* value rather than the
consumer's, and install never checks that the Secret it needs exists.

It was assembled from what seven flagship demos built with Claude Code on VIA cost
us to learn, and from what four professional-services developers found when they
audited their own Claude Code sessions for the same thing.

**237 recorded behaviours, 90 of them enforced by a check.** See `NOTES.md`,
which is generated and lists the other 147 honestly rather than implying
coverage.

> Not an official Vantiq release, and not endorsed by or affiliated with Vantiq
> as a product. This is field notes: what a handful of developers observed on
> specific versions (mostly 1.43.x and 1.44.x, plus a 1.45 pre-release build)
> while building on the platform,
> with the evidence attached so you can judge each claim yourself. Behaviour
> changes between versions, several entries say so about themselves, and an
> entry marked `unverified` means its author could not point at the failure.
> Nothing here is customer data; see `learnings/README.md` on redaction.

## Start here

**You need:** Python 3.6 or later (standard library only, nothing to `pip
install`), [Claude Code](https://claude.com/claude-code), and Claude Code connected
to Vantiq VIA, the MCP server at
`https://<your-vantiq-host>/mcp/io.vantiq.via.mcpServer`. Any scope works: a
project `.mcp.json`, or a connection added with `claude mcp add` at local or user
scope. The harness finds the connection where Claude Code does and uses the same
token for its own read-back checks, so there is nothing else to configure.

If your team commits `.mcp.json`, keep the token out of it with
`"Authorization": "Bearer ${VANTIQ_TOKEN}"`. Claude Code expands `${VAR}` and
`${VAR:-default}` there, and so does the harness.

**New Vantiq project, first session.** Get the harness once:

```bash
git clone https://github.com/Souhail-MEFTAH/vantiq-harness.git
```

Then, for each project:

```bash
python vantiq-harness/vq.py init /path/to/my-vantiq-project
```

```bash
cd /path/to/my-vantiq-project
```

```bash
claude
```

`init` does three things. It vendors the harness into the project's
`tools/vharness`. It writes the `CLAUDE.md` section that tells Claude the harness
exists, which Claude Code reads on the first turn. And it installs **hooks**, so
that every VAIL write Claude makes through VIA is read back and checked as it
happens — whether Claude remembers to check or not. If it cannot find a VIA
connection for the project at any scope, `init` says where it looked.

On macOS and most Linux distributions the interpreter is `python3`; use that
wherever this README says `python`.

**Already have a project and just want to look?** `NOTES.md` needs no install
at all, and `python vq.py check <project>` only reads. Full walkthrough in
[How to use it](#how-to-use-it).

## The problem it exists for

Almost every hour lost building on Vantiq with Claude Code and VIA had one shape:
**the write succeeds and something is broken somewhere else, or later.**

- A parameter added to a procedure on an interface-declaring service. 200. The
  procedure reads `vailErrors: null`. Every *other* procedure in that service
  stops compiling.
- A hyphen in an object key. 200. The procedure never compiles again.
- Duplicate keys in an object literal. Parses, last one silently wins.
- A variable named `it`. Breaks the whole service, every `vailErrors` clean.
- `date()` instead of `toDate()`. Compiles, pushes, returns a String, and throws
  from a different procedure hours later.

The harness exists to replace that 200 with a real answer.

## How to use it

In this order. Each step is useful on its own, so stop wherever it stops
paying.

### 1. Set the project up so Claude knows the harness is there.

```bash
python vq.py init <project>
```

Both halves of that matter. Copying the files is the easy one; a harness Claude
has not been *told* about does not get used, and instead re-derives the same
checks badly or trusts a 200.

What lands in your `CLAUDE.md`, so you know before you run it: the four
commands, a note that the hooks exist, a pointer to `NOTES.md`, and one paragraph
of doctrine. Deliberately
short — a `CLAUDE.md` listing every trap gets skimmed and ignored, and the traps
belong in `NOTES.md` where each carries the error text that earned it. What has
to be in context from the first turn is the habit, not the lookup table.

Safe to re-run, which you will after every upgrade: the section sits between
`<!-- vantiq-harness:begin -->` markers and is replaced rather than stacked, and
an existing `CLAUDE.md` is appended to, never overwritten.

`vq.py install` does the files-only half, if you would rather wire up context
yourself.

#### The hooks `init` installs

`CLAUDE.md` *tells* Claude to verify its work. A hook makes it happen anyway.
`init` adds two to the project's `.claude/settings.local.json`:

| When | What it does |
|---|---|
| after every VIA `upsert`, `insert`, `update` or `delete` of VAIL | Lints the source Claude sent, reads the resource back, and reads back its **service** too — a procedure can read clean while its service has stopped compiling. A compile error goes straight back to Claude. A lint finding goes back as context Claude can weigh, not as an error, because a linter can be wrong and the compiler cannot. |
| when the session is about to end | Re-checks everything written in the session and refuses to finish while any of it does not compile — at most twice, so an error Claude cannot fix never traps a session. |

They are **read-only**: they issue GETs and nothing else, and a self-test fails
if that ever changes. They read back through the exact VIA connection Claude
wrote through, which matters when a folder has two. If a hook cannot check — no
connection, a rejected token, a timeout — it says so once and never blocks.

`settings.local.json`, not `settings.json`, because the command is this machine's
Python by absolute path; it is the per-developer file, and `init` adds it to
`.gitignore` in a git project. Anything else already in the file is kept, and
re-running `init` refreshes the hooks rather than adding a second set.

To switch them off, set `VQ_HOOKS=off`, or remove them:

```bash
python vq.py hooks <project> off
```

`python vq.py init <project> --no-hooks` sets a project up without them.

### 2. Read `NOTES.md`. Install nothing.

223 behaviours, each with an id and the error text that earned it. This is the highest
value per minute in the repo and it costs one browser tab. Most of what it
records is not something a linter can catch — it is the afternoon you would
otherwise spend finding out why a rule that compiles never fires.

If you only ever do this, the harness has paid for itself.

### 3. Point `check` at a namespace you already have. It only reads.

```bash
python vq.py check <project>
```

`<project>` is the folder you run Claude Code in. The harness uses the VIA
connection Claude Code uses there — local scope first, then the project's
`.mcp.json`, then user scope — and prints which one, so you always know which
namespace it is reading. No writes, no config, no arguments: the application
package is discovered from the namespace itself.

If Claude Code also loads a second Vantiq connection in that folder, pointing at a
different host, the harness says so. Claude could be writing through either one,
and a write lands in whatever namespace its token belongs to.

Projects built through VIA usually have **no local VAIL at all**, because Claude
writes straight into the namespace — three on the machine this was built from
hold 527, 657 and 501 procedures and not one `.vail` file — so by default this
lints what is *deployed*. If a `src/procedures/` tree exists it
lints that instead, and it understands both the hand-maintained layout and the
Vantiq exporter's.

Expect a handful of findings on a healthy project, not hundreds. **If you get
hundreds, that is a bug in this tool rather than a verdict on your namespace** —
please open an issue. The last time that happened, 94% of what `check` reported
on real projects turned out to be its own assumptions about directory layout.

### 4. Before a demo, ask what is quietly broken and what it costs.

```bash
python vq.py health <project>
```

```bash
python vq.py ops <project>
```

`health` reports compile state at the procedure *and* service level, because a
procedure reading `vailErrors: null` on a service that declares an interface
proves nothing. `ops` measures what an idle browser tab costs per day and lists
what is scheduled — including scheduled events firing into a topic nothing
subscribes to, which is the failure that reads as healthy.

### 5. Only if you write VAIL locally: push through the gates.

```bash
python vq.py push <project> com.example.app
```

lint, snapshot, drift, push, interface, `vailErrors` at both levels, smoke. It
refuses to write if the lint fails or a signature has drifted from the deployed
interface. `allow_drift=True` is for updating the interface in the same push,
and nothing else.

### Contributing what you learned

```bash
python mine_sessions.py --out candidates.md
```

Walks your own Claude Code history and produces a redacted pile of candidates;
then follow the prompt in `EXTRACT-LEARNINGS.md`. **Read the credential census
it prints and rotate anything live** — the report is redacted, your transcripts
are not. Then open a pull request adding the result to `learnings/`, named by
your initials; `NOTES.md` is regenerated on merge. This repository is public, so
section 4 of that prompt is the publishing bar, and a reviewer holds every entry
to it.

Four people have done this so far, and the fourth still found five things the
first three had missed.

### Running the tool on itself

```bash
python selftest.py                      # 219 assertions, run after any rule change
python notes_index.py                   # maintainers: regenerate NOTES.md
python vq.py install <project>          # vendor into a project's tools/vharness
python vq.py hooks <project> off        # remove the Claude Code hooks
```

```python
from client import Client
from lint import check_namespace
check_namespace(Client(repo="<project>"), "com.example.app")
```


## What each module does

| Module | What it does |
|---|---|
| `vq.py` | The one entry point: `init`, `check`, `asset`, `health`, `ops`, `push`, `ui`, `hooks`, `selftest`, `install`, `package`. |
| `hooks.py` | The Claude Code hooks: read back every VIA write of VAIL as it happens, and check the session's writes compile before it ends. Read-only. |
| `source.py` | Position-preserving view with strings and comments blanked. Everything else builds on it. |
| `lint.py` | 31 static rules on VAIL, one per trap that has actually cost us. Reads a source tree **or a live namespace**. |
| `assetcheck.py` | 11 static rules on an **assembly** in export form: what fails at install or configuration time, in a namespace you cannot look inside. No connection needed. |
| `uilint.py` | 7 rules on a hosted console, all of them defects that shipped. |
| `client.py` | Finds the VIA connection the way Claude Code does, at local, project or user scope. Treats an error inside a 200 as an error, and knows the paths that look plausible and are wrong. |
| `push.py` | lint, snapshot, drift, push, interface, vailErrors, smoke, report. |
| `opscheck.py` | What a screen costs per poll, and per day with nobody watching. Also what is scheduled, and what it is firing into. |
| `selftest.py` | Proves every rule fires on the real failure and stays quiet on the near-miss. 219 assertions. |
| `notes_index.py` | Builds `NOTES.md` from the demo series and from `learnings/`. Maintainers only: it needs the demo-series documents. |
| `mine_sessions.py` | Walks your own Claude Code history for candidate learnings, redacts credentials, and prints a census of the ones it found. |
| `learnings/` | The pooled corpus: one file per contributor, named by initials, produced with `EXTRACT-LEARNINGS.md`. |

## Two rules about the rules

**Every rule cites the incident that earned it.** A guard whose reason is not
written down gets deleted the first time it is inconvenient, and each of these
was paid for once already.

**A rule that cries wolf is worse than no rule.** This is not a slogan, it is
the largest source of change in this package.

Run against three Vantiq namespaces it had never seen, the first version produced
**166 findings. Every one was wrong**, and the causes were all in the rules:

| Cause | Findings |
|---|---|
| a `return` inside a closure is correct, not the fall-through trap | 129 |
| the modifier list before `PROCEDURE` is open, not enumerable | 26 |
| `date(now(), "date", "epochMilliseconds")` is a real function | 12 |
| a ternary branch and a dotted path read as object keys | 3 |

Narrowed, it is clean on 439 hand-written procedures across four namespaces, and
every one of those false positives is now a self-test case asserting silence.

A separate rule was written, run against 59 occurrences in working code, tested
against the live namespace, disproved, and deleted. The disproof is recorded in
`lint.py` so nobody adds it back.

It happened again in September 2026, in a check nobody would have suspected.
Run over seven demos' source trees, `check` reported **520 findings, 474 of them
wrong**: 407 because it understood one team's directory layout and not the one
the Vantiq exporter writes, and 67 because the package rule matched `package`
case-sensitively while the exporter writes `PACKAGE`. After the fix, 32. Both
are self-test cases now, so neither can come back quietly.

The lesson generalises: **a rule is not finished until it has run against a
codebase you did not write.**

## The pooled corpus, and what it cost to trust it

`learnings/` holds one file per developer, each produced independently by
running the prompt in `EXTRACT-LEARNINGS.md` over their own Claude Code history.
151 entries arrived that way in September 2026 across four files. About a
third proved checkable, better than the ratio that file predicts.

Three of them did not survive being made into rules, and the way each died is
worth more than the entry was:

| Entry | Claim | What happened |
|---|---|---|
| DM-03 | `->` is not VAIL's lambda operator and never compiles | The rule fired on an asserted-silent case that is real shipping code. Going back to the evidence, the failing line was `updateAndGet(prev -> cnt)` — and `updateAndGet` does not exist on that instance at all, which is DM-10, from the same session. The arrow was never tested on its own. |
| PS-05 | `state` is a reserved word | A sweep found `var state` **68 times** and `state` as a parameter twice, all in working code across two demos. |
| DM-10 | `Concurrent.*` / `updateAndGet` does not exist | A sweep found **11 uses** in the Retail demo. The entry's own fix line concedes the version dependence, and a static check cannot know the version. |

Two more needed narrowing rather than deleting: `unimported-topic` was reporting
11 topic paths that already carry their own package, and `where-method-call`
matched the property path `pre.where.storeId`. Both were found the same way.

All three deletions and both narrowings are recorded in `lint.py` beside the
rule that would have been, with the evidence that killed them, so the next
person reading the entry does not re-add it.

The fourth file added one more of the same kind. NC-02 isolated `PUBLIC` as a
parse failure cleanly — same procedure, one token changed — then guessed in its
title that `PRIVATE` fails too. `PRIVATE` appears on 820 procedures in the demo
corpus, so the rule names `PUBLIC` only. And one client guard, written from an
entry that recorded the error but not the request body behind it (NC-06), was
withdrawn before release: a guard that has to guess which field holds a value
refuses valid writes that keep it somewhere else.

The sweep is the reason any of this is known. Across **1,757 `.vail` files in
seven demos**, the new rules went from 93 findings to 3, and the 3 remaining are
the shape their entry describes. The console rules ran over 32 hosted pages with
no new finding at all.

**If you add a rule from a pooled entry, sweep it before you commit it.** An
entry is one developer's afternoon; the sweep is everyone else's.

## Sharing this with another Vantiq developer

```bash
python vq.py package <dest>
```

Twelve files plus `LICENSE` and `learnings/`. **Python 3.6 or later and nothing else** — no third-party packages,
standard library only. The recipient needs Claude Code connected to Vantiq
VIA, at any scope. Nothing is hardcoded to a namespace, a server or a package:
`check` discovers the application package from the namespace itself.

What has actually been verified, stated precisely because this README asks you
to trust nothing else: a clean clone passes its self-test; every rule has been
swept against 1,757 `.vail` files from seven demos (32 findings, all plausible);
and the original rule set ran clean against three live namespaces it did not
own. The rules and client guards added since September 2026 have been swept on
disk, not yet re-run against a live namespace.

**What is deliberately left behind.** `notes_index.py` rebuilds `NOTES.md` from
documents only the maintainer has, and refuses rather than write a truncated
file. `NOTES.md` itself ships, because the 237 recorded behaviours are the most
portable thing here, and so does `learnings/`, so every entry id a rule cites
can be looked up.

**Adding your own.** Run the prompt in `EXTRACT-LEARNINGS.md` over your own
session history and open a pull request adding the result to `learnings/`. Your
entries appear as untriaged once `NOTES.md` is regenerated on merge, which is the
honest default; the ones worth enforcing become rules with your evidence quoted
in the docstring.

**What is house style, not platform truth.** One rule: `em-dash` in `uilint`.
It is off by default and needs `--house`. Every other rule is a defect that
shipped. Shipping a style rule as though it were a correctness rule is how a
shared tool earns a reputation for noise.

**What a recipient should change.** The rule docstrings cite incidents from this
team's projects ("DF-03", "SC-26"), which are ids in `NOTES.md`. Those are provenance, not
instructions, and they are worth keeping: a guard whose reason is not written
down gets deleted the first time it is inconvenient.

## What it does not do

- It does not check anything about the runtime behaviour of your agents.
- It only uses a token that sits in Claude Code's MCP configuration, as an
  `Authorization` header on the VIA connection. A connection without one gets an
  error naming where it looked, never a guess.
- Of the 237 recorded behaviours, 43 are conventions that cannot be detected
  statically and 104 more have not been triaged. `NOTES.md` lists both honestly
  rather than implying coverage: 76 enforced is a third of them, not most.
- `opscheck` measures; it does not tune. The levers are a judgement call.
- `vq.py asset` reads the export form on disk. It does not install anything, so
  it cannot tell you that an assembly installs - only that the things which are
  known to break an install are absent. The gate that would prove it (publish,
  install into a clean consumer namespace, call `healthCheck`) writes to two
  namespaces, and one of them has to be created by a person, so it is not here.
- The 1.45 half of `NOTES.md` (`AR-` ids) is one build on one host over two
  days, and several of its entries are defects, so that behaviour is expected to
  move. The entries say so individually.
- The harness still cannot name the platform version it is pointed at. VIA's
  `whoami` tool reports `buildInfo.version`, and VAIL has `Context.buildInfo`,
  but neither has a REST path the harness could use without executing something,
  and a plain GET of the resource does not perform the operation.
- The hooks check that what Claude writes **compiles**, not that it **works**:
  they never execute anything, because running a procedure can have side effects
  and a hook must not. They also cannot check a VIA update addressed by a query
  rather than a name, since they cannot tell which resource it changed, so they
  skip it rather than guess. And they have been run in exec form from the
  settings file `init` writes, against a local stand-in for Vantiq, but not yet
  inside a live Claude Code session writing to a real namespace.
- The network-facing additions of September 2026 — `Client.namespace()` and
  `assert_namespace()`, the `ars_namespace` filter in `procedures()`, `put()`,
  and the scheduled-event checks in `opscheck` — are self-tested where they are
  pure logic, but have not yet been executed against a live namespace. If
  something misbehaves against a real server, look there first, and please open
  an issue.

## License

MIT; see [`LICENSE`](LICENSE). Contributions arrive by pull request and are
accepted under the same license, so opening one is agreeing to that. Copies made
with `vq.py package`, `install` or `init` carry the `LICENSE` file with them, as
the license requires.
