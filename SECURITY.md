# Security

## Reporting a vulnerability

Please report security issues privately, using GitHub's private vulnerability
reporting for this repository: **Security → Report a vulnerability**. Do not open
a public issue for a vulnerability.

Include what you found, how to reproduce it, and what an attacker could do with
it. You will get an acknowledgement, and a fix or an explanation, through the
same private report.

This policy covers the code in this repository. Vulnerabilities in the Vantiq
platform itself are out of scope here; report them through Vantiq's own support
channels.

## What the harness does with your credentials

The harness runs with access to a Vantiq namespace, and its hooks run on every
tool call Claude makes. These are the properties it is built to hold. A way to
break any of them is a vulnerability.

- **It uses one credential, and only where it was configured.** The token comes
  from the `Authorization` header of the Vantiq VIA connection in Claude Code's
  MCP configuration for the project. It is sent only to the Vantiq host that
  connection names. A connection without a token gets an error naming where the
  harness looked, never a guess.
- **It never prints, logs or writes the token.** Not in findings, not in hook
  output, and not in the hooks' per-session state. The self-test checks this.
- **The hooks are read-only.** They issue GET requests and nothing else. The
  self-test fails if a hook issues any other method.
- **Only `push` writes to a namespace**, and it names the connection and the
  namespace before it does. `push` also executes one procedure per service it
  touched, and `ops` executes the read-model procedures it measures - the ones
  you name, or the package's `get*` procedures. Every command that connects -
  `check`, `health`, `ops`, `push` - also executes the platform builtin
  `Context.buildInfo` once, to name the build it is talking to; it returns the
  build and changes nothing. The hooks do not call it. Nothing else is executed.
- **No telemetry.** The harness contacts no host other than the configured
  Vantiq host.
- **A failing hook never blocks Claude.** A hook that cannot check - no
  connection, a rejected token, a timeout, a bug - says so and lets the session
  continue.

## Contributor tools

`maintainers/mine_sessions.py` reads a contributor's own Claude Code transcripts,
which routinely contain credentials pasted during work. It runs locally, sends
nothing anywhere, and replaces credential-shaped strings - Vantiq tokens in
either base64 alphabet, JWTs, API keys, private keys, and named secrets - before
writing its report. It prints a census of what it found so the contributor can
rotate anything live. It cannot recognise a customer name or a hostname; those
are the reviewer's job.

CI scans the whole repository for credential-shaped strings on every change.
