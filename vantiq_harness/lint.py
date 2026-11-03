# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Static checks on VAIL source, one rule per trap that has actually cost us.

Every rule here exists because code got past every check at hand and broke
anyway: on save with an error that points nowhere, somewhere else, or later.
None of them is a style preference. The docstring on each rule records the
incident, because a guard whose reason is forgotten gets deleted the first time
it is inconvenient.

Rules run against a position-preserving view with strings and comments blanked
(see source.blank), so a rule never matches its own example in a comment.
"""
from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, Optional, Set, Tuple

from .source import blank, line_of, line_text

if TYPE_CHECKING:
    from .client import Client

# --- the signature form, in every declaration style seen in the wild ---------
#
# CASE-INSENSITIVE on the modifiers, and they appear in either order. Hand-
# written code in this series uses `PRIVATE STATELESS PROCEDURE`; the platform's
# own collaboration builder writes `stateless private PROCEDURE`. An
# uppercase-only pattern does not fail loudly on the second form, it reports
# "no PROCEDURE declaration found", which reads as a broken procedure and is
# really a broken regex. That was 26 findings across three projects.
#
# The modifier list is OPEN, not enumerated. Known forms in the wild include
# `PRIVATE STATELESS`, `stateless private`, and `PRIVATE MULTI PARTITION`.
# Enumerating them meant a new combination read as "no PROCEDURE declaration
# found", which blames the procedure for the pattern's ignorance. Whatever the
# modifiers are, the declaration ends with PROCEDURE <name>(.
SIG = re.compile(r"^[ \t]*(?:\w+[ \t]+)*PROCEDURE\s+([\w.]+)\s*\(", re.M | re.I)
PRIVATE_SIG = re.compile(
    r"^[ \t]*(?:\w+[ \t]+)*?private[ \t]+(?:\w+[ \t]+)*PROCEDURE\s+([\w.]+)",
    re.M | re.I)


class Finding(object):
    """One problem a rule found: the rule, the line, the message, the offending
    source line, and the NOTES.md id of the learning that earned the rule.
    """
    def __init__(self, rule: str, line: int, message: str, snippet: str = "",
                 note: Optional[str] = None) -> None:
        self.rule, self.line, self.message, self.snippet = rule, line, message, snippet
        # Which NOTES.md id earned this rule, e.g. SC-A06. A guard whose
        # reason is not written down gets deleted the first time it is
        # inconvenient, and every one of these was paid for once already.
        self.note = note
        # Set on a moved-binding finding: the path that, published
        # to in the same tree, shows its author already knows.
        self.satisfied_by_publish: Optional[str] = None

    def __repr__(self) -> str:
        return "%s:%d %s" % (self.rule, self.line, self.message)


# ---------------------------------------------------------------- rules -----

def rule_indented_return(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A `return` inside a block does not exit the procedure.

    VAIL falls through it and the LAST top-level return is what the caller gets.
    Guard clauses written the usual way therefore do the opposite of what they
    say: a validation failure returns success. Proven by probe, not inferred.
    """
    out = []
    for m in re.finditer(r"^[ \t]+return\b", code, re.M):
        stack = _block_stack(code, m.start())
        # If ANY enclosing block is a closure, the return belongs to the closure
        # and is correct, however deeply it is nested inside if/else. Checking
        # only the innermost block flagged this, which is right:
        #
        #   EventHandlerCheckpoint.compute(id, (id, current) => {
        #       if (checkpoint.isEmpty()) { return null } else { return checkpoint }
        #   })
        #
        # The trap is a return inside control flow at PROCEDURE level.
        if "closure" in stack:
            continue
        opener = stack[-1] if stack else None
        if opener not in ("if", "else", "for", "while"):
            continue
        out.append(Finding("indented-return", line_of(text, m.start()),
                           "return inside an %s block at procedure level; VAIL falls "
                           "through it. Rewrite as if/else with one trailing "
                           "return." % opener,
                           line_text(text, m.start()), note="SC-A01"))
    return out


def _block_stack(code: str, offset: int) -> List[Any]:
    """The chain of block openers enclosing `offset`, outermost first.

    Each frame is "if", "else", "for", "while", "closure" or "object". Closures
    are written both `->` and `=>` in this platform's code, and missing the
    second form is what let a correct closure be reported as the fall-through
    trap in three separate projects.
    """
    stack = []
    for i, c in enumerate(code[:offset]):
        if c == "{":
            before = code[max(0, i - 80):i]
            tail = before.rstrip()
            if tail.endswith("->") or tail.endswith("=>") or tail.endswith("("):
                stack.append("closure")
            else:
                kw = re.search(r"\b(if|else|for|while)\s*\(?[^{]*$", before)
                stack.append(kw.group(1) if kw else "object")
        elif c == "}":
            if stack:
                stack.pop()
    return stack


def rule_groovy_it(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A variable named `it` breaks the whole service, silently.

    A service is assembled into one Groovy class and `it` is Groovy's implicit
    closure parameter. The collision fails the class assembly while every
    procedure in it reports `vailErrors: null` and the push reports success.
    Every read model on that service then 400s at runtime, which is discovered
    in a browser rather than at push time.
    """
    out = []
    for m in re.finditer(r"\b(?:var\s+it\b|for\s*\(\s*it\s+in\b)", code):
        out.append(Finding("groovy-it", line_of(text, m.start()),
                           "a variable named `it` collides with Groovy's implicit "
                           "closure parameter and breaks the whole service; "
                           "vailErrors will not catch it.",
                           line_text(text, m.start()), note="SC-26"))
    return out


# A rule that was written and then DELETED, recorded so nobody adds it back.
#
# `WHERE k == k` where `k` is also a parameter looks like it must shadow the
# column. It does not. Tested against the live namespace by asking the cold-chain
# agent about each of five shipments in turn and checking the row it came back
# with: 5 of 5 correct. The pattern appears 59 times in one demo's shipping code.
# A rule flagging all 59 would have been the guard that cries wolf, and the whole
# linter would have been switched off within a week.
#
# If a shadowing failure is ever reproduced, add the rule WITH the reproduction.


# Statement keywords. Using one as a variable name is a parse error at the USE
# site, not the declaration, and the reported position points at the blank line
# before it. SC-A02 and SC-A03 in NOTES.md.
#
# `match` joins them from NR-06, and the failure is not a parse error at all:
# `var match = ""` then `match.length()` bound as a procedure PATH - "The
# procedure '<pkg>.match.length' referenced by the procedure
# '<pkg>.ReportScraper.stripSectionPrefix' could not be found." Renaming to
# `bestKey` compiled. The reporter notes only `match` was tried, so it is
# unknown which other names collide, and it does not occur in the 1,757 .vail
# files this rule was swept against.
RESERVED = ("update", "rule", "delete", "insert", "select", "publish", "match")

# Rejected at the DECLARATION, and only as a parameter name. NR-05:
# `{"code": "io.vantiq.vail.syntax.error", "message": "illegal parameter name
# 'map'"}`, followed by "use of undeclared variable 'map'" at every reference.
# Renaming to `keyMap` compiled.
RESERVED_PARAM = ("map",)

# NOT reserved, on the evidence, and recorded so it does not come back.
#
# PS-05 reports that parameters named `rule` and `state` did not compile while
# `detectionRule` and `sensorState` did, and lists `state` and `filter` as
# reserved alongside the statement keywords. `rule` is already here on its own
# evidence, but `state` and `filter` were added and then removed: a sweep over
# seven demos found `var state = {...}` 68 times and `state` as a PARAMETER
# twice, all of it in shipping code that works, and `filter` never. PS-05's
# evidence is a task report rather than a platform error, and its own author
# scopes several of that file's entries to one namespace.
#
# So `state` is either version- or namespace-specific, or it was something else
# in that procedure. Flagging it would have produced 70 findings on working code
# the first time anyone ran this.


def rule_reserved_var(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A variable OR PARAMETER named after a statement keyword breaks the parser.

    `var update = {...}` fails on the NEXT reference with "')' encountered when
    parsing VAIL name" pointing at the previous, blank, line. Expensive to find
    because both the message and the position are misleading.

    Parameters are checked too, because that is where the pooled learnings found
    it: `map` as a parameter name is rejected at the declaration (NR-05). The
    platform's own `createProcedure` lint gate does not detect reserved-word
    identifiers, so nothing upstream of this catches it.
    """
    out = []
    for m in re.finditer(r"\bvar\s+(%s)\b" % "|".join(RESERVED), code):
        out.append(Finding("reserved-var", line_of(text, m.start()),
                           "`%s` is a statement keyword; as a variable name it breaks "
                           "the parser at its use site with an error pointing at the "
                           "wrong line." % m.group(1),
                           line_text(text, m.start()),
                           note="NR-06" if m.group(1) == "match" else "SC-A02"))
    for name, offset in _params(code):
        if name in RESERVED or name in RESERVED_PARAM:
            out.append(Finding("reserved-var", line_of(text, offset),
                               "parameter `%s` is a statement keyword; the platform "
                               "rejects the declaration ("
                               "\"illegal parameter name\") and validateVAIL does "
                               "not catch it." % name,
                               line_text(text, offset),
                               note="NR-05" if name in RESERVED_PARAM else "SC-A02"))
    return out


def _param_span(code: str) -> Optional[Tuple[int, int]]:
    """(start, end) offsets of the parameter list in the PROCEDURE declaration.

    `start` is the open paren, `end` its match. Returns None when there is no
    declaration, which is the case for rule text and for a bare fragment.
    """
    m = SIG.search(code)
    if not m:
        return None
    i = m.end() - 1
    depth = 0
    while i < len(code):
        if code[i] == "(":
            depth += 1
        elif code[i] == ")":
            depth -= 1
            if depth == 0:
                return m.end() - 1, i
        i += 1
    return None


def _params(code: str) -> Iterator[Any]:
    """Yield (name, offset) for each declared parameter.

    Offsets are into the blanked view, which is offset-identical to the source,
    so a Finding can still report against the original text.
    """
    span = _param_span(code)
    if not span:
        return
    start, end = span
    pos = start + 1
    for part in code[start + 1:end].split(","):
        pm = re.match(r"(\s*)(\w+)", part)
        if pm:
            yield pm.group(2), pos + len(pm.group(1))
        pos += len(part) + 1


def rule_while_loop(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """VAIL has no `while`. FOR is the only loop.

    The parser reads the `{` as an object literal and reports "'var' encountered
    when expecting the closing '}' for an object definition", which sends you to
    a perfectly good variable declaration somewhere else.
    """
    out = []
    for m in re.finditer(r"\bwhile\s*\(", code):
        out.append(Finding("while-loop", line_of(text, m.start()),
                           "VAIL has no while loop; the parser reads the block as an "
                           "object literal and blames an unrelated line.",
                           line_text(text, m.start()), note="SC-A06"))
    return out


def rule_sort_closure(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """`sort()` takes a field NAME, not a closure.

    `list.sort(entry -> entry.expiryDate)` fails at parse time with
    "'-' expression must be in the form <exprs> - <exprs>": the arrow is read as
    a minus. The working form is `list.sort("expiryDate")`, ascending only.
    """
    out = []
    for m in re.finditer(r"\.sort\s*\(\s*[^)\"']*->", code):
        out.append(Finding("sort-closure", line_of(text, m.start()),
                           "sort() takes a field name in quotes, not a closure; `->` "
                           "parses as a minus.",
                           line_text(text, m.start()), note="SC-18"))
    return out


def rule_map_keys(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A VAIL map is a Groovy LinkedHashMap: `keySet()`, not `keys()`.

    Compiles clean, pushes clean, throws MissingMethodException at call time. A
    read model that aggregates into a map passes every health check and dies on
    first use.
    """
    out = []
    for m in re.finditer(r"\.keys\s*\(\s*\)", code):
        out.append(Finding("map-keys", line_of(text, m.start()),
                           "a map is a Groovy LinkedHashMap: use keySet(). keys() "
                           "compiles and throws at call time.",
                           line_text(text, m.start()), note="SC-19"))
    return out


def _one_argument_at_most(code: str, start: int) -> bool:
    """Whether the call whose `(` ends at `start` closes before a second argument.

    Pass the BLANKED view, so a comma or a bracket inside a string is not one. A
    call that never closes does not compile, and that is the platform's to report.
    """
    depth = 1
    for j in range(start, len(code)):
        c = code[j]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if not depth:
                return True
        elif c == "," and depth == 1:
            return False
    return False


def rule_date_call(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """`date(x)` compiles, pushes, reports no vailErrors, and returns no date.

    Given a string, literal or variable, it returns the String; given a date, a
    `java.lang.Class`; given nothing, null (1.45.0-SNAPSHOT, commit df21f4c). The
    parser is `toDate(...)`. The wrong one surfaces much later as
    "No signature of method: java.lang.String.toEpochMilli()", thrown from a
    different procedure than the one containing the bug.
    """
    out = []
    header = SIG.search(code)
    # Only with no argument or one. `date(now(), "date", "epochMilliseconds")` is
    # the real function, and matching a bare `date(` flagged it twelve times in one
    # unseen codebase, every one of them correct. What the argument holds cannot be
    # known here, and need not be: the SC-A09 probe in maintainers/probes.py found
    # no single argument that comes back a date. Two arguments are undocumented
    # too, but nobody has seen what they do, so they stay quiet.
    for m in re.finditer(r"(?<![\w.])date\s*\(", code):
        # `PROCEDURE date(when String)` declares one, and calls nothing.
        if header and header.end() == m.end():
            continue
        if not _one_argument_at_most(code, m.end()):
            continue
        out.append(Finding("date-call", line_of(text, m.start()),
                           "`date()` needs a value and two representations. With one "
                           "argument or none it returns no date (a String, given a "
                           "string) and fails much later somewhere else; the parser "
                           "is `toDate()`.",
                           line_text(text, m.start()), note="SC-A09"))
    return out


def rule_delete_without_where(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """DELETE without a WHERE clause is a parse error.

    The delete-all idiom is an always-true predicate:
    `DELETE com.x.Thing WHERE ars_createdAt != null`.
    """
    out = []
    for m in re.finditer(r"^\s*DELETE\s+[\w.]+\s*$", code, re.M):
        out.append(Finding("delete-no-where", line_of(text, m.start()),
                           "DELETE requires a WHERE clause; use "
                           "`WHERE ars_createdAt != null` to mean all.",
                           line_text(text, m.start()), note="SC-A08"))
    return out


def _in_property_position(text: str, start: int) -> bool:
    """True when the token at `start` is a KEY, not a value or a path segment.

    A key is preceded, ignoring whitespace and comments, by `{` or `,`. Two
    things break without this check and both were found in one procedure of an
    unseen codebase:

      dealer == null ? null : dealer.name     the ternary branch reads as a key
      claim.claimId, claim.dealerCode : ...   the path tail reads as a key

    Both produced confident duplicate-key findings on correct code.
    """
    i = start - 1
    while i >= 0:
        c = text[i]
        if c.isspace():
            i -= 1
            continue
        if c == ".":
            return False
        return c in "{,"
    return False


def _scan_keys(text: str) -> Iterator[Any]:
    """Yield (path, offset, key) for every object key, quoted or bare.

    This rule cannot use the blanked view: the keys that actually bit us were
    QUOTED ("ITM-02"), and blanking strings erases exactly what it needs to see.
    So it walks the source itself, skipping comments and stepping over string
    CONTENT while still recognising a string that sits in key position.

    `path` is the chain of enclosing brace/bracket offsets, so keys are only
    compared against their siblings. The same key at two nesting depths is
    normal and must not be reported.
    """
    i, n = 0, len(text)
    stack = []
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        if c == "/" and nxt == "/":
            i = text.find("\n", i)
            if i == -1:
                break
            continue
        if c == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            i = (j + 2) if j != -1 else n
            continue

        if c in "{[":
            stack.append(i)
            i += 1
            continue
        if c in "}]":
            if stack:
                stack.pop()
            i += 1
            continue

        if c in ('"', "'"):
            quote, j = c, i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == quote:
                    break
                j += 1
            literal = text[i + 1:j]
            k = j + 1
            while k < n and text[k] in " \t":
                k += 1
            if k < n and text[k] == ":" and _in_property_position(text, i):
                yield tuple(stack), i, literal
            i = j + 1
            continue

        m = re.match(r"[A-Za-z_][\w]*", text[i:])
        if m:
            k = i + m.end()
            while k < n and text[k] in " \t":
                k += 1
            # `?:` and `::` are not key syntax; a single colon after an
            # identifier inside an object is.
            if (k < n and text[k] == ":" and text[k:k + 2] != "::" and stack
                    and _in_property_position(text, i)):
                yield tuple(stack), i, m.group(0)
            i += m.end()
            continue

        i += 1


def rule_duplicate_key(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A repeated key in an object literal: the LAST one silently wins.

    A per-item table was remapped many-to-one and ended up with `ITM-02` written
    three times. VAIL parsed it, kept 698 instead of 61, and the demo opened
    with two years of stock cover on a line that was supposed to be thin. A
    keyed table is the wrong shape for a many-to-one remap, and the failure is
    invisible because it still parses.
    """
    seen: Dict[Tuple[Any, str], int] = {}
    dupes: Dict[Tuple[Any, str], List[int]] = {}
    for path, offset, key in _scan_keys(text):
        ident = (path, key)
        if ident in seen:
            dupes.setdefault(ident, [seen[ident]]).append(offset)
        else:
            seen[ident] = offset
    out = []
    for (path, key), offsets in sorted(dupes.items(), key=lambda kv: kv[1][0]):
        out.append(Finding("duplicate-key", line_of(text, offsets[0]),
                           "key `%s` appears %d times among the same siblings "
                           "(lines %s); the last value wins and the others are "
                           "lost silently."
                           % (key, len(offsets),
                              ", ".join(str(line_of(text, o)) for o in offsets))))
    return out


def rule_unquoted_key(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A key containing a hyphen must be quoted, or the procedure stops compiling.

    Object keys are emitted bare and VAIL accepts that only for identifiers.
    Profile ids look like PRF-CLINICAL, and a bare hyphen inside a property list
    is a parse error rather than a warning: the write returns HTTP 200 and the
    procedure simply never compiles again.
    """
    out = []
    for m in re.finditer(r"(?<![\"\w.])([A-Za-z_][\w]*(?:-[\w]+)+)\s*:", code):
        out.append(Finding("unquoted-key", line_of(text, m.start()),
                           "key `%s` contains a hyphen and is not quoted; this is a "
                           "parse error the write will still accept."
                           % m.group(1),
                           line_text(text, m.start())))
    return out


def rule_mojibake(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """UTF-8 bytes read back as CP1252 and stored inside the string literals.

    An em-dash is U+2014, E2 80 94 in UTF-8. Read as CP1252 that is a-circumflex,
    euro sign, right double quote, and in one demo the resulting three-character
    sequence was written INTO the VAIL source. Not a rendering fault a charset
    header can fix: every finding those agents wrote carried it into the database
    and onto the screen.

    Checked on the RAW text, not the blanked view, because it lives in strings.
    """
    out = []
    for m in re.finditer(u"[âÃÂ][-ÿ‘-”€]", text):
        out.append(Finding("mojibake", line_of(text, m.start()),
                           "UTF-8 read as CP1252 and stored in the source; this "
                           "travels into the database and onto the screen.",
                           line_text(text, m.start()), note="DF-22"))
    return out


def rule_declared_name(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """The declared name must match the path the file sits at.

    push derives name and serviceName from the filesystem layout, so a
    declaration that disagrees writes one procedure and leaves another stale.

    Rule text has no PROCEDURE declaration and is not a broken procedure, so it
    is skipped rather than reported as one.
    """
    m = SIG.search(code)
    expect = ctx.get("expect")
    if not m:
        if _is_rule(code):
            return []
        return [Finding("no-signature", 1, "no PROCEDURE declaration found")]
    if not expect:
        return []
    # `expect` may be SEVERAL readings of the same path, because there is more
    # than one layout in the wild and a file is fine if it matches any of them.
    # See _expected_names.
    wanted = (expect,) if isinstance(expect, str) else tuple(expect)
    if m.group(1) in wanted:
        return []
    return [Finding("name-mismatch", line_of(text, m.start()),
                    "declares `%s` but its path says `%s`"
                    % (m.group(1), " or ".join("`%s`" % w for w in wanted)))]


def rule_package(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A missing package line writes the procedure outside its namespace.

    Skipped for rule text, where the opposite is true and `rule_topic_package`
    is the check that applies.

    CASE-INSENSITIVE, and that is not a detail. This rule was written to match
    `package` exactly while `SIG` above already carried a long comment about
    VAIL keywords appearing in either case - the platform's own exporter writes
    `PACKAGE com.example.app` in every generated file. The mismatch reported 67
    files as having no package declaration when all 67 declared one, which is
    the same lesson SIG paid 26 findings for and this rule did not inherit.
    """
    if _is_rule(code):
        return []
    if not re.search(r"^\s*package\s+[\w.]+", code, re.M | re.I):
        return [Finding("no-package", 1, "no package declaration")]
    return []


# ---------------------------------------------------------------------------
# Rules below arrived from the pooled professional-services learnings of
# 2026-09. Four developers audited their own Claude Code history independently
# and filed 151 entries between them; these are the ones a static check can
# catch. The id in each docstring (DM-nn, NC-nn, NR-nn, PS-nn) is the entry in
# learnings/, where the full evidence and its provenance live.
#
# Entries corroborated by more than one contributor are the strongest signal in
# the whole corpus, and they are marked as such.
# ---------------------------------------------------------------------------

def _is_rule(code: str) -> bool:
    """True when this is RULE text rather than a procedure.

    Rules and procedures are different resources with opposite package rules,
    and before this the linter read a rule as a broken procedure: "no PROCEDURE
    declaration found" plus "no package declaration", neither of which is true.
    """
    if SIG.search(code):
        return False
    return bool(re.search(r"^\s*(?:RULE\s+\w+|WHEN\s+EVENT\s+OCCURS)", code,
                          re.M | re.I))


# A topic path in a WHEN clause, a PUBLISH, or an import. Service events are
# `<pkg>.<Service>/<event>` and are NOT affected by the package-prefix trap, so
# only paths that start with a slash are interesting here.
_TOPIC_LITERAL = re.compile(r"\"(/[\w./-]+)\"")

# The first segment of a WHEN path that names a resource's events rather than
# a topic. See rule_topic_package and AR-N22.
RESOURCE_EVENTS = ("sources", "services", "types")


def names_path(text: str, path: str) -> bool:
    """True when `text` names exactly the topic `path`, not a longer one.

    A substring test let `/p/retryDelivery` count as naming `/p/retry`, which
    suppressed the finding for a rule nothing publishes to. A dot continues the
    path only when a word follows it: a sentence ending in the path still names
    it.
    """
    return re.search(re.escape(path) + r"(?![\w/-]|\.\w)", text) is not None


def rule_topic_package(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A `package` line in a topic-triggered RULE moves the event binding.

    Two entries, two different inputs, and both are right:

      * PS-02, cost hours: a path that is NOT `/topics/...` has the package
        prepended whole. `/demo/eda/simTick` in package `demo.eda` became
        `/demo.eda/demo/eda/simTick`, and the stored rule carries
        `{"code":"io.vantiq.rulemgr.vail.resource.unrecognized","message":"The
        resource associated with the event binding '/demo/eda/simTick' is not
        recognized."}`. There is no topic at the rewritten path, so the rule
        compiles, never fires, and nothing points at the package line.
      * AR-N08, on 1.45: `"/topics/<name>"` - the documented form - has the
        `/topics/` prefix REPLACED by the package, so the rule binds to
        `/<package>/<name>`. That is survivable, and a shipped asset survives
        it: its rule declares `package com.vantiq.accel.notify.Hub` and binds
        `"/topics/retry"`, and its procedure publishes to
        `"/com.vantiq.accel.notify.Hub/retry"`. The rule fires.

    So the `/topics/` form is reported as a binding that MOVED, and `check_tree`
    drops it when something in the tree publishes to the qualified path. This
    matters more than it looks: the old single claim flagged that working asset,
    and a rule that flags working code is the one failure this harness cannot
    afford. Service-event-triggered rules are unaffected either way, so only a
    slash-leading path is considered.
    """
    if not _is_rule(code):
        return []
    # Case-insensitive: the exporter writes `PACKAGE` (see rule_package).
    pkg = re.search(r"^\s*package\s+([\w.]+)", code, re.M | re.I)
    if not pkg:
        return []
    out = []
    for m in re.finditer(r"WHEN\s+EVENT\s+OCCURS\s+ON\s+(\"[^\"]*\")", text,
                         re.I):
        topic = _TOPIC_LITERAL.search(m.group(1))
        if not topic:
            continue
        path, package = topic.group(1), pkg.group(1)
        # Resource events are not topics, and the package touches none of them
        # (AR-N22): a source's events, a service's events, a type's events.
        # Notification Hub binds `/sources/...` and `/services/.../<Event>`
        # from packaged rules, and its approval scenarios pass end to end.
        if path.lstrip("/").split("/", 1)[0] in RESOURCE_EVENTS:
            continue
        documented = re.match(r"^/topics/(.+)$", path)
        if documented and "." in documented.group(1).split("/", 1)[0]:
            # A topic whose first segment is dotted is already qualified, and
            # is left alone (AR-N22): Callback.register returns
            # /topics/io.vantiq/services/Callback/<id>, a packaged rule
            # receives it, and its resolved resourceBinding shows the path
            # unchanged.
            continue
        if documented:
            bound = "/%s/%s" % (package, documented.group(1))
            # The rule's own text naming its real path - in its comment, for the
            # consumers who publish to it - settles it even with no tree to
            # search, which is the case in the hooks.
            if names_path(text, bound):
                continue
            finding = Finding(
                "rule-topic-package", line_of(text, pkg.start()),
                "this rule declares a package and binds `%s`, so it actually "
                "binds `%s`: the package replaces `/topics`. Unless something "
                "publishes to `%s`, or consumers are told to, publish there or "
                "remove the package line." % (path, bound, bound),
                line_text(text, pkg.start()), note="AR-N08")
            # check_tree drops this when the tree names the bound path.
            finding.satisfied_by_publish = bound
        else:
            finding = Finding(
                "rule-topic-package", line_of(text, pkg.start()),
                "this rule binds topic `%s` and declares a package; the package "
                "is prepended to the whole path, so the binding resolves to a "
                "resource that does not exist (io.vantiq.rulemgr.vail.resource."
                "unrecognized) and the rule silently never fires. Create "
                "topic-triggered rules with no package line." % path,
                line_text(text, pkg.start()), note="PS-02")
        out.append(finding)
    return out


def rule_unimported_topic(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """An unqualified topic path in packaged VAIL is prefixed with the package.

    NR-18, cost hours. A publisher in `package com.demo.missile` and a rule in
    `package com.demo.missile.SimControl` each had `"/missiledefense/tick"`
    silently prefixed with their own package and landed on two different topics.
    The scheduled publish loop ran without errors and the subscriber never
    fired. Fixed with `import topic "/missiledefense/tick"` in all three files,
    then verified live.

    The same shape as NR-17 below: in packaged VAIL, an unqualified name is
    resolved INTO the package, and the resulting miss is silent.

    UNQUALIFIED is the operative word, and it is what keeps this quiet. A sweep
    over seven demos found 11 topic paths that already carry their own package -
    `PUBLISH event TO TOPIC "/com.meridian.logistics.Agents.FleetAssetMonitoring
    /tasks/..."` from a file in `package com.meridian.logistics...` - in code
    that ships and works. Those are self-qualified and cannot be prefixed into
    the wrong place, so only a path that does NOT begin with the file's own
    top-level package is reported. That left 3 findings, which is the shape
    NR-18 describes.
    """
    pkg = re.search(r"^\s*package\s+([\w.]+)", code, re.M | re.I)
    if not pkg:
        return []
    root = pkg.group(1).split(".")[0]
    imported = set(_TOPIC_LITERAL.findall(
        " ".join(re.findall(r"^\s*import\s+topic\s+.*$", text, re.M))))
    # A packaged RULE's WHEN clause belongs to `rule-topic-package`, which
    # reports the same line with the CORRECT fix: delete the package line, do
    # not add an import. Two findings for one defect is the noise this harness
    # is most careful about, so only one of them speaks.
    arms = r"PUBLISH\b[^\n]*?\bTO\s+TOPIC|SUBSCRIBE\s+TO\s+TOPIC"
    if not _is_rule(code):
        arms += r"|WHEN\s+EVENT\s+OCCURS\s+ON"
    out, seen = [], set()
    for m in re.finditer(r"(?:%s)\s+(\"[^\"]*\")" % arms, text, re.I):
        topic = _TOPIC_LITERAL.search(m.group(1))
        if not topic or topic.group(1) in imported:
            continue
        if topic.group(1).lstrip("/").startswith(root + "."):
            continue
        if topic.group(1) in seen:
            continue
        seen.add(topic.group(1))
        out.append(Finding(
            "unimported-topic", line_of(text, m.start()),
            "topic `%s` is referenced from a packaged file with no matching "
            "`import topic`; the package is prepended silently, so publisher "
            "and subscriber can land on different topics with no error."
            % topic.group(1),
            line_text(text, m.start()), note="NR-18"))
    return out


# System services that must be imported by name in a packaged file. ONE entry,
# because one is all anybody has watched fail (NR-17). The trap is general - any
# unqualified system service name resolves into the file's package - but a list
# of guesses is how a linter earns a reputation for noise. Add a name here WITH
# the error text that earned it.
SYSTEM_SERVICES = ("Notification",)


def rule_unimported_system_service(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """An unqualified system service inside a packaged file resolves into it.

    NR-17, cost hours, and the worst kind of failure this platform has: a rule
    calling `Notification.sendPayloadToAll(...)` never fired, nothing appeared
    in the app OR THE ERROR LOG, and records just stayed in their initial state.
    `Notification` had resolved to `com.vantiq.demo.triage.Notification`:

        The procedure 'com.vantiq.demo.triage.Notification.sendPayloadToAll'
        ... could not be found

    and a rule with a compile error does not run. Fixed with
    `import service Notification` at the top of the file.
    """
    if not re.search(r"^\s*package\s+[\w.]+", code, re.M):
        return []
    out = []
    for svc in SYSTEM_SERVICES:
        if re.search(r"^\s*import\s+service\s+%s\b" % svc, code, re.M):
            continue
        m = re.search(r"(?<![\w.])%s\s*\.\s*\w+\s*\(" % svc, code)
        if not m:
            continue
        out.append(Finding(
            "unimported-system-service", line_of(text, m.start()),
            "`%s` is a system service called from a packaged file with no "
            "`import service %s`; it resolves into this package, the compile "
            "fails, and a rule with a compile error runs silently never."
            % (svc, svc),
            line_text(text, m.start()), note="NR-17"))
    return out


def rule_bare_array_type(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A parameter declared as bare `Array` is resolved as a missing custom type.

    NR-07. The compile error names a type that was never written and says
    nothing about arrays:

        "The type '<pkg>.Array' referenced by the procedure
        '<pkg>.ReportScraper.stripSectionPrefix' could not be found. Please
        either define the type or remove the reference."

    `bareKeys Array` -> `bareKeys String Array` compiled.

    NC-04 is the same trap in the RETURN position, found independently, and it
    fails at binding rather than at parse:

        "code": "io.vantiq.rulemgr.vail.referenced.resource.not.found",
        "message": "The type 'Array' referenced by the procedure
        'AlertService.findOpenAlerts' could not be found.  Please either define
        the type or remove the reference."

    `void` is not a keyword either and fails the same way; that reporter noted
    it in the same session but did not capture the raw error, so it is named in
    the message rather than claimed as separately evidenced. Dropping the
    annotation entirely compiled clean, and `Object` works if one is wanted.
    """
    span = _param_span(code)
    if not span:
        return []
    start, end = span
    out = []
    pos = start + 1
    for part in code[start + 1:end].split(","):
        words = part.replace("Required", " ").split()
        if len(words) == 2 and words[1] == "Array":
            out.append(Finding(
                "bare-array-type", line_of(text, pos),
                "parameter `%s` is declared as bare `Array`; without an element "
                "type it parses as a reference to a custom type named `Array` "
                "in this package. Write `%s <Element> Array`."
                % (words[0], words[0]),
                line_text(text, pos), note="NR-07"))
        pos += len(part) + 1
    ret = re.match(r"\s*:\s*(Array|void)\b", code[end + 1:])
    if ret:
        out.append(Finding(
            "bare-array-type", line_of(text, end),
            "`%s` is not a return-type keyword; it is looked up as an ordinary "
            "type name, and binding fails with \"The type '%s' ... could not be "
            "found\". Omit the return type, or use `Object`."
            % (ret.group(1), ret.group(1)),
            line_text(text, end), note="NC-04"))
    return out


# What may legitimately follow the parameter list without a colon. `HIDDEN`
# appears 12 times in the demo corpus and is a declaration modifier, not a
# return type; without this allowlist `missing-return-colon` reports every one
# of them.
DECL_SUFFIX = ("HIDDEN", "WITH")


def rule_missing_return_colon(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A return type needs a leading colon: `(params): Type`, not `(params) Type`.

    NC-01. The form without the colon is what the platform's own bundled
    documentation shows, which is how it gets written, and the compiler answers
    with an error carrying no line number and no clue:

        {"error":"Errors found parsing VAIL text:",
         "code":"com.accessg2.ag2rs.parse.errors"}

    `validateVAIL` passes it with zero warnings (NC-09), so nothing upstream of
    a real compile catches it. Of 1,477 typed declarations in the demo corpus,
    every single one uses the colon.
    """
    span = _param_span(code)
    if not span:
        return []
    end = span[1]
    tail = code[end + 1:]
    m = re.match(r"[ \t]*([A-Za-z_][\w.]*)", tail)
    if not m or m.group(1).upper() in DECL_SUFFIX:
        return []
    return [Finding(
        "missing-return-colon", line_of(text, end),
        "return type `%s` needs a leading colon - `(...): %s`. Without it the "
        "parser fails with a bare `com.accessg2.ag2rs.parse.errors` carrying no "
        "line number, and validateVAIL reports nothing."
        % (m.group(1), m.group(1)),
        line_text(text, end), note="NC-01")]


def rule_end_terminator(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A procedure body does not take a trailing `END`.

    NC-01, from the same session. `END` is in the platform's bundled
    documentation example and the real compiler rejects it, again with the
    line-less `com.accessg2.ag2rs.parse.errors`. It does not appear once in the
    1,757 .vail files this was swept against.
    """
    return [Finding("end-terminator", line_of(text, m.start()),
                    "a trailing `END` does not terminate a VAIL procedure body "
                    "and is a parse error; delete it.",
                    line_text(text, m.start()), note="NC-01")
            for m in re.finditer(r"^[ \t]*END[ \t]*$", code, re.M)]


def rule_public_modifier(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """`PUBLIC` is not a visibility modifier and breaks the parser.

    NC-02, isolated cleanly: `PROCEDURE AlertService.pingTest(): String` was
    created successfully, and changing ONLY that first line to
    `PUBLIC PROCEDURE AlertService.pingTest2(): String` reproduced
    `com.accessg2.ag2rs.parse.errors`. Procedures are callable by default; no
    modifier is needed to expose one.

    That entry adds "(and presumably `PRIVATE`)" in its title, and the
    presumption is WRONG. `PRIVATE` appears on 820 procedures in the demo corpus
    and works; this harness's `private-cross-service` check exists because the
    platform enforces it. So this rule names `PUBLIC` only, and the guess about
    `PRIVATE` is recorded here rather than acted on - it is the one part of an
    otherwise cleanly-isolated entry that nobody watched fail.
    """
    return [Finding("public-modifier", line_of(text, m.start()),
                    "`PUBLIC` is not a VAIL visibility modifier and is a parse "
                    "error; procedures are callable by default, so remove it. "
                    "(`PRIVATE` is real and unaffected.)",
                    line_text(text, m.start()), note="NC-02")
            for m in re.finditer(r"^[ \t]*PUBLIC[ \t]+(?=(?:\w+[ \t]+)*PROCEDURE\b)",
                                 code, re.M | re.I)]


def rule_insert_object_literal(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """`INSERT {...} INTO Type` does not parse; the form is `INSERT Type(...)`.

    NC-07. The object-literal shape is the one everybody reaches for and it
    fails whether or not the result is assigned:

        "code": "io.vantiq.vail.syntax.error",
        "message": "'{' encountered when parsing VAIL name."

    `INSERT Alert(sensorId: targetSensorId, ...)` compiled and ran. There is no
    `RETURNING` clause, so to get the row back, follow with a separate
    `SELECT ONE ... WHERE <natural key>`. The call form appears 157 times in the
    demo corpus and the object-literal form never.
    """
    return [Finding("insert-object-literal", line_of(text, m.start()),
                    "`INSERT {...} INTO Type` is a parse error (\"'{' "
                    "encountered when parsing VAIL name\"); write "
                    "`INSERT Type(field: value, ...)`.",
                    line_text(text, m.start()), note="NC-07")
            for m in re.finditer(r"\bINSERT\s*\{", code, re.I)]


def rule_when_alias(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A rule's WHEN clause must bind its payload with `AS <name>`.

    NC-05. The trigger payload is NOT implicitly called `event`, including for
    `MESSAGE ARRIVES FROM`, whose documented example uses a bare `event.message`
    and does not work:

        "code": "io.vantiq.vail.syntax.error",
        "message": "use of undeclared variable 'event'"

    It compiles clean and previews with no lint warnings, then fails at bind.
    Adding `AS event` to the WHEN, body otherwise unchanged, ran successfully.

    Only fires when the body actually dereferences the unbound name, so a rule
    that ignores its payload stays quiet.
    """
    if not _is_rule(code):
        return []
    out = []
    for m in re.finditer(r"^[ \t]*WHEN\b[^\n]*$", code, re.M | re.I):
        clause = m.group(0)
        alias = re.search(r"\bAS\s+(\w+)", clause, re.I)
        if alias:
            continue
        body = code[m.end():]
        used = re.search(r"(?<![\w.])event\s*\.", body)
        if not used:
            continue
        out.append(Finding(
            "when-alias", line_of(text, m.start()),
            "this WHEN binds no payload alias but the body reads `event.`; the "
            "payload is not implicitly named `event` and this fails at bind "
            "with \"use of undeclared variable 'event'\". Add `AS event`.",
            line_text(text, m.start()), note="NC-05"))
    return out


def rule_rule_name_dot(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A rule's name cannot contain a `.`.

    PS-01, a forced deviation recorded across independent task reports: a rule
    named after the service it belongs to, `AlertService.onAnomaly`, will not
    save, because the rule-name grammar rejects the dot. Only the event path
    inside the WHEN clause may carry dots. The package comes from the
    `package` line, never from the name: 293 rules across three demos and four
    assets each name themselves with one identifier.
    """
    if not _is_rule(code):
        return []
    out = []
    for m in re.finditer(r"^[ \t]*RULE\s+(\w+(?:\.\w+)+)", code, re.M | re.I):
        out.append(Finding(
            "rule-name-dot", line_of(text, m.start()),
            "the rule name `%s` contains a `.`, which the rule-name grammar "
            "rejects, so the rule will not save. Name it `%s`; the dotted path "
            "belongs in the WHEN clause." % (m.group(1), m.group(1).replace(".", "_")),
            line_text(text, m.start()), note="PS-01"))
    return out


def rule_topic_new_value(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A topic event carries `value`; `newValue` belongs to a type's events.

    NR-19: a rule on `WHEN EVENT OCCURS ON "/topics/..."` read
    `event.newValue`, got null, and was found only through ArsRuleSnapshot
    error records. Every topic-triggered rule in the corpus - 244 of them,
    including those the platform generates for agents - reads `.value`, and
    none reads `newValue`.

    Only the WHEN clause's own alias is checked, and only until the body
    assigns to it: the generated rules start `event = event.value`, after which
    `event.newValue` is a field of the payload, and correct.
    """
    if not _is_rule(code):
        return []
    out = []
    for m in re.finditer(r"^[ \t]*WHEN\s+(?:EVENT|PUBLISH)\s+OCCURS\s+ON\b([^\n]*)",
                         code, re.M | re.I):
        # The path is a string, which `code` has blanked; read it from `text`.
        topic = re.search(r"\"/topics/[^\"]*\"", text[m.start(1):m.end(1)])
        alias = re.search(r"\bAS\s+(\w+)", m.group(1), re.I)
        if not topic or not alias:
            continue
        name = re.escape(alias.group(1))
        body = code[m.end():]
        use = re.search(r"(?<![\w.])%s\s*\.\s*newValue\b" % name, body)
        if not use or re.search(r"(?<![\w.])%s\s*=(?!=)" % name, body[:use.start()]):
            continue
        at = m.end() + use.start()
        out.append(Finding(
            "topic-new-value", line_of(text, at),
            "`%s.newValue` in a rule triggered by a topic: a topic event's payload "
            "is `%s.value`, and `newValue` - a type event's field - reads null."
            % (alias.group(1), alias.group(1)),
            line_text(text, at), note="NR-19"))
    return out


def rule_modifier_on_standalone(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """Procedure modifiers are only accepted on SERVICE procedures.

    NR-08. Copying a service procedure out to a standalone scratch procedure to
    probe something takes the modifier with it, and the insert fails:

        {"code":"io.vantiq.rulemgr.vail.illegal.procedure.modifier","message":
         "Illegal use of the procedure modifier(s) 'stateless' for non-service
         procedure '<pkg>.probeDateMath'.  Procedure modifiers may only be
         applied to service procedures."}

    A service procedure is named `Service.operation`; an undotted name is
    standalone.
    """
    m = SIG.search(code)
    if not m:
        return []
    if "." in m.group(1):
        return []
    head = code[m.start():m.start(1)]
    mods = [w for w in re.findall(r"\w+", head) if w.upper() != "PROCEDURE"]
    if not mods:
        return []
    return [Finding(
        "modifier-on-standalone", line_of(text, m.start()),
        "`%s` is a standalone procedure (no `Service.` in its name) and carries "
        "the modifier(s) %s; modifiers are only legal on service procedures."
        % (m.group(1), ", ".join("`%s`" % w for w in mods)),
        line_text(text, m.start()), note="NR-08")]


# Methods that BIND and then throw, because a VAIL DateTime is a raw
# java.time.Instant and has only the Instant API. Every name here appears in a
# quoted MissingMethodException; the Instant methods that DO work
# (toEpochMilli, plusSeconds, minusSeconds, plusMillis, minusMillis) are the
# near-miss cases the self-test asserts silence on.
INSTANT_TRAPS = ("getMillis", "toMillis", "toLong",
                 "minusMinutes", "plusMinutes", "minusHours", "plusHours",
                 "minusDays", "plusDays")


def rule_instant_method(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A VAIL DateTime is a `java.time.Instant`, so most date methods throw.

    NR-09 and PS-04, independently. These compile, push clean, and throw at
    execution:

        groovy.lang.MissingMethodException: No signature of method:
        java.time.Instant.toLong() is applicable for argument types: () values: []

        No signature of method: java.time.Instant.minusMinutes() is applicable
        for argument types: (Long) values: [10]
        Possible solutions: minusMillis(long), minusNanos(long)

    PS-04 adds `.toMillis()` from a second namespace: "binds but throws at
    runtime". Use `now().toEpochMilli()` and do millisecond arithmetic yourself,
    or `minusSeconds`/`plusSeconds`, which are real Instant methods.
    """
    out = []
    for m in re.finditer(r"\.(%s)\s*\(" % "|".join(INSTANT_TRAPS), code):
        out.append(Finding(
            "instant-method", line_of(text, m.start()),
            "`.%s()` does not exist on java.time.Instant, which is what a VAIL "
            "DateTime is; it compiles and throws MissingMethodException at "
            "execution. Use toEpochMilli() and millisecond arithmetic."
            % m.group(1),
            line_text(text, m.start()), note="NR-09"))
    for m in re.finditer(r"\btoInteger\s*\(\s*now\s*\(\s*\)", code):
        out.append(Finding(
            "instant-method", line_of(text, m.start()),
            "`toInteger(now())` throws: now() is a java.time.Instant. Use "
            "`now().toEpochMilli()`.",
            line_text(text, m.start()), note="NR-09"))
    return out


# Functions that do not exist, and whose absence is invisible because an
# unqualified call is silently package-qualified: `dateDiff(...)` becomes
# `<pkg>.dateDiff(...)`, a procedure nobody wrote, and the failure is
# `io.vantiq.rulemgr.vail.referenced.resource.not.found` at store time. The
# platform's own createProcedure lint gate does no identifier resolution, so it
# passes every one of these.
MISSING_BUILTINS = {
    # PS-04: 121 occurrences of the not-found error across one team's
    # transcripts. Do date arithmetic on the Instant instead.
    "dateDiff": "no such builtin; subtract toEpochMilli() values",
    "dateAdd": "no such builtin; use plusSeconds()/minusSeconds()",
    # DM-05: probed deliberately. `Encode.base64` is the primitive that exists;
    # these four spellings all fail to compile.
    "toBase64": "the base64 builtin is `Encode.base64(...)`",
    "encodeBase64": "the base64 builtin is `Encode.base64(...)`",
}


def rule_missing_builtin(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A call to a builtin that does not exist is silently package-qualified.

    PS-04 and DM-05. `dateDiff(...)` resolves to `<pkg>.dateDiff(...)` - a
    procedure in the current package that nobody wrote - and fails at store or
    compile time with `io.vantiq.rulemgr.vail.referenced.resource.not.found`,
    naming a procedure path rather than saying the function is missing. The
    platform's createProcedure lint gate does not resolve identifiers and passes
    it. Dotted spellings (`Base64.encode`, `Utils.base64Encode`) fail the same
    way and are caught by the dotted arm below.
    """
    out = []
    for name, advice in sorted(MISSING_BUILTINS.items()):
        for m in re.finditer(r"(?<![\w.])%s\s*\(" % name, code):
            out.append(Finding(
                "missing-builtin", line_of(text, m.start()),
                "`%s()` is not a VAIL builtin; unqualified, it resolves to a "
                "procedure in this package that does not exist. %s."
                % (name, advice),
                line_text(text, m.start()),
                note="DM-05" if "base64" in name.lower() else "PS-04"))
    for m in re.finditer(r"(?<![\w.])(?:Base64\s*\.\s*encode|"
                         r"Utils\s*\.\s*base64Encode)\s*\(", code):
        out.append(Finding(
            "missing-builtin", line_of(text, m.start()),
            "the base64 builtin is `Encode.base64(...)`; this spelling fails to "
            "compile (DM-05 probed four of them).",
            line_text(text, m.start()), note="DM-05"))
    # SC-A18, by probe: there is no `Object.keys`. Shipping code calls
    # `Object.clone` 290 times and `Object.keys` never.
    for m in re.finditer(r"(?<![\w.])Object\s*\.\s*keys\s*\(", code):
        out.append(Finding(
            "missing-builtin", line_of(text, m.start()),
            "`Object.keys()` is not available in VAIL; a map's keys are "
            "`x.keySet()`.", line_text(text, m.start()), note="SC-A18"))
    # PS-03: `random()` and `random(n)` compile, then throw a cast exception
    # when they run, and the handler dies before its PUBLISH. Shipping code
    # calls `Math.random(min, max)` 127 times and a bare `random()` never.
    for m in re.finditer(r"(?<![\w.])random\s*\(", code):
        out.append(Finding(
            "missing-builtin", line_of(text, m.start()),
            "a bare `random()` compiles and throws when it runs, killing the "
            "handler around it; use `Math.random(min, max)`.",
            line_text(text, m.start()), note="PS-03"))
    return out


# The SECOND rule written and then deleted, recorded so nobody adds it back.
#
# DM-03 states that "VAIL's lambda operator is `=>`, not `->`" and that `->`
# "never compiles on any version". A rule flagging every `->` was written, and
# the self-test caught it firing on this, which is correct code from a real
# Vantiq project already in the suite as an asserted-silent case:
#
#     var ids = things.map(t -> {
#         var id = t.id
#         return id
#     })
#
# Going back to the evidence, DM-03 does not hold up. The failing line was
# `Bogus.updateAndGet(prev -> cnt)` - and `updateAndGet` does not exist on that
# instance AT ALL, which is DM-10, from the same session an hour earlier. The
# conclusion that the arrow was at fault came from reading the operators
# reference afterwards, not from probing `->` against `=>` in isolation. A docs
# read is not a failure anybody watched.
#
# `sort-closure` is not affected and stays: its parse error is first-hand, and
# `sort()` takes a field NAME, so a closure of either arrow style is wrong there
# whatever the lambda operator is.
#
# If `->` is ever watched failing on its own - same code, both arrows, one
# compiles and one does not - add the rule WITH that reproduction.


def rule_exception_placeholder(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """`exception()` messages are Java MessageFormat: `{0}`, never `{}`.

    DM-04. The refusal path fires correctly and the caller gets "can't parse
    argument number" INSTEAD OF the real message, so the bug reads as a broken
    gate rather than a broken format string. Changing
    `'this operation ({}).'` to `'this operation ({0}).'` produced a readable
    refusal on re-test.

    `log.error("... {}", [...])` is the opposite convention and is correct; only
    `exception()` is flagged.
    """
    out = []
    for m in re.finditer(r"(?<![\w.])exception\s*\(", code):
        # Depth is counted on the BLANKED view so a paren inside the message
        # string cannot end the argument list early; the `{}` is then looked for
        # in the raw text, because that is where the string content still is.
        j, depth = m.end(), 1
        while j < len(code) and depth:
            if code[j] == "(":
                depth += 1
            elif code[j] == ")":
                depth -= 1
            j += 1
        if "{}" in text[m.end():j]:
            out.append(Finding(
                "exception-placeholder", line_of(text, m.start()),
                "`exception()` uses Java MessageFormat placeholders; a bare `{}` "
                "raises \"can't parse argument number\" and REPLACES the message "
                "you wrote. Use `{0}`, `{1}`.",
                line_text(text, m.start()), note="DM-04"))
    return out


# The THIRD rule written and then deleted, recorded so nobody adds it back.
#
# DM-10 reports `stateVar.updateAndGet((prev) => {...})` failing with the method
# not found, and concludes that the `Concurrent.*` atomics in the Vantiq MCP
# server's own service-state docs "do not exist there" - the MCP server being
# pre-release and documenting a newer runtime than the instance being edited.
# A rule flagging `.updateAndGet(` was written, and the sweep found 11 uses in
# the Retail demo's shipping code:
#
#     defaultStoreId.updateAndGet((v) => { return storeDefault })
#
# So the atomics DO exist, on some versions. DM-10 says as much in its own fix
# line - "unless the instance's version is confirmed to support the Concurrent.*
# atomics" - and a static check cannot know the version it is linting for.
#
# This is a CONVENTION, not a rule: on an instance that rejects it, service
# state variables are plain typed properties set by direct assignment
# (`Bogus = rows[0].count`), and the trade-off is real - plain scalar state is
# not replicated and resets on failover, which is DM-11's silent scheduled-
# procedure death. Confirm the instance before depending on either.


def rule_where_method_call(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A method call inside a WHERE clause binds as a procedure reference.

    NR-12, cost hours. Identifiers in a WHERE qualification are resolved against
    the queried type and the procedure namespace - never as method calls - so
    `WHERE memberName.contains("x")` fails to compile with:

        {"code":"io.vantiq.rulemgr.vail.referenced.resource.not.found",
         "message":"The procedure '<pkg>.memberName.contains' referenced by the
         procedure '<pkg>.searchMembers' could not be found."

    Reproduced on both a plaintext and an encrypted field, to rule out
    encryption as the cause. Filter in code after the query, or use the raw
    document form: `WITH where = {prop: {"$regex": needle, "$options": "i"}}`
    (NR-11), which is the only substring search VAIL has.

    Scoped to the remainder of the LINE, deliberately: a WHERE spread over
    several lines will be under-reported rather than over-reported.

    The keyword must not be preceded by a dot. `\bWHERE\b` alone matched the
    property path `pre.where.storeId` in the Retail demo and reported a correct
    ternary as a bad query - one finding, on the first sweep, on code nobody
    here wrote.
    """
    out = []
    # Not followed by `=`: `where = target.trim()` assigns a variable that
    # happens to be called `where`, and `WITH where = {...}` is the fix this
    # rule recommends. Neither is a WHERE clause. The first flagged working
    # code in the Notification Hub asset on 1.45.
    for m in re.finditer(r"(?<![\w.])WHERE\b(?!\s*=)", code, re.I):
        end = code.find("\n", m.end())
        clause = code[m.end():end if end != -1 else len(code)]
        call = re.search(r"\b\w+\s*\.\s*\w+\s*\(", clause)
        if not call:
            continue
        out.append(Finding(
            "where-method-call", line_of(text, m.start()),
            "`%s` is a method call inside a WHERE clause; identifiers there "
            "resolve against the queried type and the procedure namespace, so "
            "this binds as a missing procedure path. Filter after the query, or "
            "use `WITH where = {...}` with $regex."
            % call.group(0).strip().rstrip("("),
            line_text(text, m.start()), note="NR-12"))
    return out


def rule_where_ternary(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A `?:` inside a WHERE clause stops the procedure being generated.

    DF-02, from the Defense demo's defect log:

        SELECT ONE assetId, name FROM Asset
        WHERE assetType == (plat != null ? plat.assetType : "uas") AND ...

    reported no vailErrors and emitted no error record. The whole procedure
    failed service-procedure generation, and one of twelve agents produced
    nothing for any event since import; only executing it directly showed
    why. 2,488 WHERE clauses in shipping code carry no ternary. Hoist it into
    a variable before the query.

    Scoped to the rest of the line, as rule_where_method_call is.
    """
    out = []
    for m in re.finditer(r"(?<![\w.])WHERE\b(?!\s*=)", code, re.I):
        end = code.find("\n", m.end())
        clause = code[m.end():end if end != -1 else len(code)]
        if not re.search(r"\?(?![.?])[^\n]*:", clause):
            continue
        out.append(Finding(
            "where-ternary", line_of(text, m.start()),
            "a `?:` inside a WHERE clause: the procedure saves with no vailErrors "
            "and then fails to generate, silently. Compute the value into a "
            "variable before the query.",
            line_text(text, m.start()), note="DF-02"))
    return out


def rule_dollar_operator_collapse(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """Two `$` operator keys in one object literal collapse to the last key.

    NR-22, cost hours. A date-range filter written the obvious way:

        {bookdate: {"$gte": start, "$lte": end}}

    silently applied ONE bound - object-literal construction kept only the last
    operator key. It parses, it runs, and it returns the wrong rows. The comment
    left beside the fix: "Two "$" operator keys in one VAIL object literal
    silently collapse to the last key (the $gte bound was being dropped), so the
    range must be expressed as an $and of single-operator objects."

        {"$and": [{bookdate: {"$gte": start}}, {bookdate: {"$lte": end}}]}

    Reuses the sibling-aware key scanner, so `$and` and `$or` at DIFFERENT
    nesting depths - the correct form above - stay quiet.
    """
    siblings: Dict[Any, List[Tuple[int, str]]] = {}
    for path, offset, key in _scan_keys(text):
        if key.startswith("$"):
            siblings.setdefault(path, []).append((offset, key))
    out = []
    for path, found in sorted(siblings.items(), key=lambda kv: kv[1][0][0]):
        if len(found) < 2:
            continue
        out.append(Finding(
            "dollar-operator-collapse", line_of(text, found[0][0]),
            "%s are operator keys on the same object (lines %s); VAIL keeps "
            "only the last and drops the others silently. Express it as an "
            "`$and` of single-operator objects."
            % (", ".join("`%s`" % k for _o, k in found),
               ", ".join(str(line_of(text, o)) for o, _k in found)),
            line_text(text, found[0][0]), note="NR-22"))
    return out


def rule_dynamic_source(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """The source name in `SELECT ... FROM SOURCE` is a compile-time literal.

    DM-01, settled by a deliberate probe rather than guessed. A procedure
    `zzTmpDynamicSourceProbe(srcName String)` doing `SELECT ONE FROM SOURCE s`
    where `s` held the parameter value: "Confirmed: the source name in
    `SELECT ... FROM SOURCE` is a compile-time literal - VAIL resolved the
    variable `s` as a source *named* `s`."

    There is no dynamic source selection in VAIL at all, so an environment
    cannot be chosen at runtime. One procedure per source binding, with
    everything else shared in a common procedure the entry points call.
    """
    span = _param_span(code)
    locals_ = set(n for n, _o in _params(code))
    locals_.update(re.findall(r"\bvar\s+(\w+)", code))
    if not locals_:
        return []
    out = []
    for m in re.finditer(r"\bFROM\s+SOURCE\s+(\w+)", code, re.I):
        if span and span[0] <= m.start() <= span[1]:
            continue
        if m.group(1) not in locals_:
            continue
        out.append(Finding(
            "dynamic-source", line_of(text, m.start()),
            "`FROM SOURCE %s` names a source literally called `%s`; the binding "
            "is resolved at compile time and the variable's value is never "
            "read. One procedure per source binding."
            % (m.group(1), m.group(1)),
            line_text(text, m.start()), note="DM-01"))
    return out


# Resource names that must be `system.`-qualified inside a packaged file.
#
# AR-F8, verified on 1.45.0-SNAPSHOT: `SELECT ONE FROM llms WHERE name == x`
# compiles with no vailErrors and then fails at RUNTIME with
# `io.vantiq.resource.not.found: The requested instance ('llms') of the types
# resource could not be found`. `system.llms` works. The same was seen on
# UPSERT and DELETE of `system.mcpservers`. The mechanism is the package:
# inside one, an unqualified name resolves to `<package>.X`, so the platform
# goes looking for a type nobody wrote - which is also why it cannot be caught
# at compile time, and why this rule exists at all.
#
# The list is deliberately short. `services`, `documents`, `procedures`,
# `types` and `users` are NOT here: they behave as reserved names in some
# contexts, and a rule that flags a spelling which works is worse than one
# that misses. Every name below is one the 1.45 corpus writes qualified in
# working code.
SYSTEM_ONLY = ("llms", "mcpservers", "semanticindexes", "genaiflows",
               "assemblyconfigs", "resourceconfigs", "projects", "catalogs",
               "tokens", "secrets", "serviceusers", "sources")

# The keywords are case-insensitive and the resource name is NOT: system
# resources are lower case, and with the whole pattern case-insensitive a
# packaged type of one's own called `Projects` or `Tokens` - which correctly
# resolves into the package - was told to become `system.projects`.
SYSTEM_VERB = re.compile(
    r"\b(?i:FROM|INTO|UPSERT|INSERT|UPDATE|DELETE)\s+(%s)\b" % "|".join(SYSTEM_ONLY))


def rule_unqualified_system_resource(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """An unqualified system resource compiles, then fails when it runs.

    AR-F8. Only fires in a file with a `package` line, because the trap IS the
    package: without one there is nothing for the bare name to resolve into.
    """
    if not re.search(r"^[ \t]*package\s+\S+", code, re.M | re.I):
        return []
    out = []
    for m in SYSTEM_VERB.finditer(code):
        name = m.group(1)
        out.append(Finding(
            "unqualified-system-resource", line_of(text, m.start(1)),
            "`%s` inside a package resolves to `<package>.%s`, not the system "
            "resource. It compiles clean and fails at runtime with "
            "io.vantiq.resource.not.found; write `system.%s`"
            % (name, name, name),
            line_text(text, m.start(1)), note="AR-F08"))
    return out


def rule_mcpserver_null(text: str, code: str, ctx: Dict[str, Any]) -> List[Finding]:
    """A null field in an MCP server definition breaks the whole namespace.

    AR-B5, both halves verified on 1.45: a null inside `ars_properties` (for
    example `toolPrefix: null`) makes EVERY MCP call to that server fail with
    `com.accessg2.ag2rs.data.duplicate.object.found: More than one instance of
    type: ArsMcpServer with qual: [ars_namespace:<ns>] was found` as soon as
    the namespace holds two servers - the lookup appears to lose its name
    filter, so one bad field takes out the other server too. A top-level
    `instructions: null` fails `initialize` with
    `NullPointerException: Cannot invoke "java.util.Map.get(Object)" because
    "docRef" is null`. Leaving the field out entirely works in both cases.

    Only `<key>: null` is flagged, in a file that writes an MCP server. A
    `== null` comparison is the commonest line in VAIL and has nothing to do
    with this.
    """
    if not re.search(r"\b(?:UPSERT|INSERT|UPDATE)\s+(?:system\.)?mcpservers\b",
                     code, re.I):
        return []
    out = []
    # An object-literal field only: after `{` or `,`. Without that, the else
    # branch of a ternary - `cond ? x : null` - read as a field named `x`.
    for m in re.finditer(r"[{,]\s*(\w+)\s*:\s*null\b", code):
        out.append(Finding(
            "mcpserver-null", line_of(text, m.start()),
            "`%s: null` in a file that writes an MCP server: a null field "
            "breaks the server's endpoint, and a null in ars_properties breaks "
            "every MCP call in the namespace. Leave the field out instead"
            % m.group(1),
            line_text(text, m.start()), note="AR-B05"))
    return out


RULES = [rule_package, rule_declared_name,
         rule_indented_return, rule_groovy_it, rule_duplicate_key,
         rule_unquoted_key, rule_reserved_var, rule_while_loop,
         rule_sort_closure, rule_map_keys, rule_date_call,
         rule_delete_without_where, rule_mojibake,
         # pooled professional-services learnings, 2026-09
         rule_topic_package, rule_unimported_topic,
         rule_unimported_system_service, rule_bare_array_type,
         rule_modifier_on_standalone, rule_instant_method,
         rule_missing_builtin,
         rule_exception_placeholder,
         rule_where_method_call, rule_where_ternary, rule_dollar_operator_collapse,
         rule_dynamic_source,
         rule_missing_return_colon, rule_end_terminator, rule_public_modifier,
         rule_insert_object_literal, rule_when_alias,
         rule_rule_name_dot, rule_topic_new_value,
         # 1.45, from the asset-reusability corpus
         rule_unqualified_system_resource, rule_mcpserver_null]


# ------------------------------------------------------------ cross-file ----

# Service procedures known to be invoked asynchronously even though they read
# like builtins. `Hash.md5` is the one with a quoted failure (NR-03); any
# procedure the tree or namespace actually defines is added at scan time, which
# is where this check gets its precision. Do not populate this from the docs.
ASYNC_SERVICES = ("Hash",)


def cross_file(files: Dict[str, str]) -> List[Tuple[str, Finding]]:
    """Checks that need the whole tree rather than one file.

    Two of them, and both are real errors the platform reports late:

      * `io.vantiq.rulemgr.vail.procedure.not.visible`. A PRIVATE procedure
        cannot be called from outside its own service. That surfaced when
        ApiGateway tried to read the profile catalogue directly; caught at push,
        but cheaper here.
      * a method chained onto a procedure invocation, which needs to know which
        names ARE procedures - see `_chained_calls`.
    """
    private: Dict[str, Set[str]] = {}
    known: Set[str] = set()
    # Keyed by the service the DECLARATION names, not by the folder. The
    # exporter writes `procedures/<package path>/<Service>_<proc>.vail`, where
    # the folder is the package and the service is in the file name, so the
    # folder-derived key above is empty for every exported asset. The
    # declaration is authoritative in both layouts.
    declared_private: Dict[str, Set[str]] = {}
    for path, text in files.items():
        svc = os.path.basename(os.path.dirname(path))
        code = blank(text)
        for m in PRIVATE_SIG.finditer(code):
            private.setdefault(svc, set()).add(m.group(1).split(".")[-1])
            if "." in m.group(1):
                owner, proc = m.group(1).rsplit(".", 1)
                declared_private.setdefault(owner.split(".")[-1], set()).add(proc)
        for m in SIG.finditer(code):
            known.add(m.group(1).split(".")[-1])

    out = []
    for path, text in files.items():
        svc = os.path.basename(os.path.dirname(path))
        code = blank(text)
        for m in re.finditer(r"\b([A-Z]\w+)\.(\w+)\s*\(", code):
            other, proc = m.group(1), m.group(2)
            if other == svc:
                continue
            if proc in private.get(other, set()):
                out.append((path, Finding(
                    "private-cross-service", line_of(text, m.start()),
                    "`%s.%s` is PRIVATE to %s and cannot be called from %s."
                    % (other, proc, other, svc), line_text(text, m.start()), note="PS-13")))
        for finding in _chained_calls(text, code, known):
            out.append((path, finding))
        for finding in _nested_private(text, code, declared_private):
            out.append((path, finding))
    return out


NESTED_CALL = re.compile(r"\b([A-Z]\w+)\.(\w+)\s*\(\s*([A-Z]\w+)\.(\w+)\s*\(")


def _nested_private(text: str, code: str, declared_private: Any) -> List[Finding]:
    """One private call nested inside another throws at runtime.

    AR-B7, verified on 1.45: `Svc.summarize(Svc.attempt(x))`, both PRIVATE
    STATELESS in the same service, compiles and then throws
    `ClassCastException: class java.util.LinkedHashMap cannot be cast to class
    io.reactivex.rxjava3.core.MaybeSource` once the inner call completes. The
    error record points at the OUTER public call site, because private
    procedures get no record of their own, so the stack blames a procedure
    that is fine. Two statements - `var r = Svc.attempt(x)` then
    `Svc.summarize(r)` - work.

    Needs the whole tree, because whether a name is private is declared in
    another file. A single-file lint cannot know, which is why this is here and
    not in `check_text`.
    """
    out = []
    for m in NESTED_CALL.finditer(code):
        outer_svc, outer_proc, inner_svc, inner_proc = m.groups()
        if outer_svc != inner_svc:
            continue
        privates = declared_private.get(outer_svc, set())
        if outer_proc in privates and inner_proc in privates:
            out.append(Finding(
                "nested-private-call", line_of(text, m.start()),
                "`%s.%s(%s.%s(...))`: two PRIVATE procedures of the same "
                "service nested in one expression compiles, then throws "
                "ClassCastException (LinkedHashMap -> MaybeSource) at runtime, "
                "reported at the outer public call site. Assign the inner "
                "result to a variable first"
                % (outer_svc, outer_proc, inner_svc, inner_proc),
                line_text(text, m.start()), note="AR-B07"))
    return out


def _chained_calls(text: str, code: str, known: Any) -> List[Finding]:
    """A method chained onto a procedure invocation is a compile error.

    NR-03. A procedure invocation is treated as async and cannot have further
    expressions applied in the same statement:

        {"code":"io.vantiq.rulemgr.vail.method.chain.async.statement",
         "message":"Chained expressions cannot be applied to a VAIL procedure
         invocation."}

    flagged at the column of the FIRST chained call, which is not where the
    procedure invocation is. `Hash.md5(report.filename).encodeHex().toString()`
    became two statements:

        var failedHash = Hash.md5(report.filename)
        var failedId = failedHash.encodeHex().toString()

    and compiled clean. Seen twice, in two sessions.

    This only fires on a name the scan KNOWS is a procedure - one defined in the
    tree or the namespace, or an evidenced entry in ASYNC_SERVICES. Chaining
    onto a genuine builtin is fine, and a rule that could not tell the two apart
    would report most of the codebase.
    """
    out = []
    for m in re.finditer(r"\b([A-Z]\w+)\s*\.\s*(\w+)\s*\(", code):
        if m.group(1) not in ASYNC_SERVICES and m.group(2) not in known:
            continue
        j, depth = m.end(), 1
        while j < len(code) and depth:
            if code[j] == "(":
                depth += 1
            elif code[j] == ")":
                depth -= 1
            j += 1
        k = j
        while k < len(code) and code[k] in " \t":
            k += 1
        if k >= len(code) or code[k] != ".":
            continue
        out.append(Finding(
            "chained-procedure-call", line_of(text, m.start()),
            "`%s.%s(...)` is a procedure invocation and cannot have a method "
            "chained onto it in the same statement; the compiler reports the "
            "column of the chained call, not of the invocation. Assign it to a "
            "variable first." % (m.group(1), m.group(2)),
            line_text(text, m.start()), note="NR-03"))
    return out


# ----------------------------------------------------------------- driver ---

def check_text(text: str, expect: Any = None) -> List[Finding]:
    """Every single-file rule against one VAIL source. Returns [Finding].

    `expect` is what the declared name should be, derived from the file's
    path; pass None where there is no path to compare against.
    """
    code = blank(text)
    m = SIG.search(code)
    params = []
    if m:
        # Parameter names, for the shadowing rule. Everything between the open
        # paren and its match, first identifier of each comma-separated part.
        depth, i = 0, m.end() - 1
        start = i
        while i < len(code):
            if code[i] == "(":
                depth += 1
            elif code[i] == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        for part in code[start + 1:i].split(","):
            pm = re.match(r"\s*(\w+)", part)
            if pm:
                params.append(pm.group(1))
    ctx = {"expect": expect, "params": params}
    out = []
    for rule in RULES:
        out.extend(rule(text, code, ctx))
    return out


def check_namespace(client: Client, package: str,
                    linted: Optional[List[str]] = None) -> Dict[str, List[Finding]]:
    """Lint what is DEPLOYED, with no local source tree.

    This is the common case, not the exception. Of the Vantiq projects on this
    machine, one keeps VAIL in src/procedures/ and at least three others (527,
    657 and 501 procedures) are built directly in the namespace through VIA and
    have no .vail files at all. A harness that can only read a source tree is a
    harness for one project.

    Returns {fqn: [Finding]}. The name and package checks are skipped: there is
    no path to disagree with, and the package is implied by serviceName.
    """
    skip = {"no-package", "name-mismatch"}
    results = {}
    sources = client.procedures(package)
    for fqn, script in sources.items():
        if not script:
            continue
        if linted is not None:
            linted.append(fqn)
        found = [f for f in check_text(script) if f.rule not in skip]
        if found:
            results[fqn] = found
    # cross-file wants paths shaped like .../<Service>/<name>.vail so it can
    # read the service from the directory; synthesise that shape from the FQN.
    # Keyed by FQN. Keying by <Service>/<name> collapsed five services that each
    # own an ActiveCollabsGetAll into one, and printed the same finding five
    # times with no way to tell which service it belonged to.
    as_paths = {}
    for fqn, script in sources.items():
        parts = fqn.split(".")
        as_paths[os.path.join(".".join(parts[:-1]), parts[-1])] = script
    for path, finding in cross_file(as_paths):
        results.setdefault(path.replace(os.sep, "."), []).append(finding)
    return results


# Files the platform wrote and nobody can edit. `check_namespace` already skips
# these by `ars_createdBy == "system"`; a source tree has no such field, so the
# banner the exporter puts at the top is what identifies them. Linting code
# nobody can change is noise by definition.
GENERATED = re.compile(r"GENERATED\s*--?\s*DO NOT EDIT", re.I)


def _expected_names(dirpath: str, filename: str) -> Tuple[str, ...]:
    """Every name this path could legitimately declare.

    There are two layouts in the wild and only one of them was supported, which
    made `check_tree` unusable on the common case:

      hand-maintained   src/procedures/<Service>/<operation>.vail
      Vantiq export     procedures/<pkg>/<dirs>/<Service>_<operation>.vail

    The exporter writes the second. Against seven demos, assuming only the first
    produced 407 name-mismatch findings and every single one was this - a rule
    reporting that the platform's own export format is wrong. A file is correct
    if it matches EITHER reading, so both are returned.
    """
    short = filename[:-5]
    svc = os.path.basename(dirpath)
    names = []
    if svc == "_package":
        names.append(short)
    else:
        names.append("%s.%s" % (svc, short))
    if "_" in short:
        # <Service>_<operation> -> Service.operation, first underscore only:
        # operations themselves contain underscores (a2a_dispatchPlan).
        names.append(short.replace("_", ".", 1))
    return tuple(dict.fromkeys(names))


def check_tree(root: str,
               linted: Optional[List[str]] = None) -> Dict[str, List[Finding]]:
    """Every .vail under root. Returns {path: [Finding]}.

    `linted`, a list if given, receives each path actually linted, so a caller
    can tell "clean" from "nothing was there".
    """
    files, results = {}, {}
    for dirpath, _dirs, names in os.walk(root):
        for fn in sorted(names):
            if not fn.endswith(".vail"):
                continue
            path = os.path.join(dirpath, fn)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            if GENERATED.search(text[:400]):
                continue
            files[path] = text
            if linted is not None:
                linted.append(path)
            found = check_text(text, _expected_names(dirpath, fn))
            if found:
                results[path] = found
    for path, finding in cross_file(files):
        results.setdefault(path, []).append(finding)
    _drop_satisfied_bindings(files, results)
    return results


def _drop_satisfied_bindings(files: Dict[str, str],
                             results: Dict[str, List[Finding]]) -> None:
    """Remove moved-binding findings the tree shows its author already knows.

    A packaged rule binding `"/topics/retry"` really binds `/<package>/retry`
    (AR-N08). The defect is an author who does not know that, and so publishes
    to `/topics/retry` and waits for a rule that never fires. Two shipped
    assets show the two ways an author who DOES know shows it:

      * a procedure in the tree publishes to the qualified path (Notification
        Hub's retry topic);
      * the qualified path is named in the tree, because the publisher is not
        in it at all: IntersectionTwin's `Readings` rule is an ingestion point
        for consumers, its comment names the real path, and its README tells
        consumers to publish there. Suppressing only on an in-tree PUBLISH
        flagged that working asset.

    So the bound path appearing anywhere in the tree's raw text settles it. The
    finding is raised per file, where neither is visible; it is settled here,
    where the whole tree is.
    """
    # Raw text, NOT the blanked view: `blank` wipes string contents and
    # comments, which are exactly where the path is named.
    corpus = "\n".join(files.values())
    for path in list(results):
        kept = [f for f in results[path]
                if not (f.satisfied_by_publish
                        and names_path(corpus, f.satisfied_by_publish))]
        if kept:
            results[path] = kept
        else:
            del results[path]
