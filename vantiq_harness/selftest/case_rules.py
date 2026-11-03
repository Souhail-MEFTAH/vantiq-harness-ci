# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Every lint rule against the code that earned it, and the near-miss that must
stay quiet; the source blanking under them; cross-file checks; tree
layouts; and the notes the findings cite.
"""
import io
import os

from ..lint import check_text, cross_file
from ..source import blank


HEAD = "package com.atlas.health\n\nSTATELESS PROCEDURE Svc.thing(): Object\n\n"


def case(name, body, rule, should_fire, expect="Svc.thing", head=HEAD,
         also=()):
    """One rule against one snippet, plus every OTHER rule against it.

    `also` is the set of rule ids that are allowed to fire alongside the
    subject. Anything else firing is a failure, and that is not pedantry: for a
    long time this suite collected the collateral findings and threw them away,
    so a new rule could report on all forty snippets and the run still printed
    "0 failure(s)". The first new rule added after that changed was a general
    `->` rule; it fired on the asserted-silent closure case, and going back to
    its evidence showed the entry behind it was wrong. See the recorded deletion
    in lint.py. That is the whole value of this suite and it needs the collateral
    check to work.
    """
    found = check_text(head + body, expect)
    fired = [f for f in found if f.rule == rule]
    other = sorted(set(f.rule for f in found if f.rule != rule))
    unexpected = [r for r in other if r not in also]
    ok = bool(fired) == should_fire and not unexpected
    return ok, name, rule, fired, unexpected


CASES = []


# --- indented return: the guard clause that returns success ------------------
CASES.append(("guard clause that falls through", """
if (args.profileId == null) {
    return {ok: false}
}
return {ok: true}
""", "indented-return", True))


CASES.append(("if/else with one trailing return", """
var out = {ok: true}
if (args.profileId == null) {
    out = {ok: false}
}
return out
""", "indented-return", False))


# --- Groovy `it` -------------------------------------------------------------
CASES.append(("loop variable named it", """
var rows = []
for (it in things) {
    rows = rows + [it]
}
return rows
""", "groovy-it", True))


CASES.append(("loop variable named item", """
var rows = []
for (item in things) {
    rows = rows + [item]
}
return rows
""", "groovy-it", False))


# --- the rule we deliberately do NOT have ------------------------------------
# `WHERE k == k` with a parameter named k was tested against the live namespace
# and filters correctly, 5 of 5. It appears 59 times in shipping code. Anything
# that flags it is crying wolf, so this case asserts silence.
SHADOW_HEAD = ("package com.atlas.health\n\n"
               "STATELESS PROCEDURE Svc.thing(itemId String): Object\n\n")


CASES.append(("WHERE itemId == itemId is NOT flagged (tested: it filters)", """
var rows = SELECT * FROM com.atlas.health.Item WHERE itemId == itemId
return rows
""", "param-shadow", False, "Svc.thing", SHADOW_HEAD))


# --- reserved words ----------------------------------------------------------
CASES.append(("variable named update", """
var update = {snapshotId: "S1"}
UPDATE com.atlas.health.Snapshot(update) WHERE snapshotId == "S1"
return update
""", "reserved-var", True))


CASES.append(("variable named patch", """
var patch = {snapshotId: "S1"}
UPDATE com.atlas.health.Snapshot(patch) WHERE snapshotId == "S1"
return patch
""", "reserved-var", False))


# --- no while loop -----------------------------------------------------------
CASES.append(("a while loop", """
var i = 0
while (i < 10) {
    i = i + 1
}
return i
""", "while-loop", True))


CASES.append(("a FOR loop", """
var n = 0
for (x in things) {
    n = n + 1
}
return n
""", "while-loop", False))


# --- sort takes a field name -------------------------------------------------
CASES.append(("sort with a closure", """
var s = lots.sort(entry -> entry.expiryDate)
return s
""", "sort-closure", True))


CASES.append(("sort with a field name", """
var s = lots.sort("expiryDate")
return s
""", "sort-closure", False))


# --- map is a LinkedHashMap --------------------------------------------------
CASES.append(("map.keys()", """
var ks = byLocation.keys()
return ks
""", "map-keys", True))


CASES.append(("map.keySet()", """
var ks = byLocation.keySet()
return ks
""", "map-keys", False))


# --- date() versus toDate() --------------------------------------------------
CASES.append(("date() instead of toDate()", """
var d = date("2026-08-12T06:00:00Z")
return d
""", "date-call", True))


CASES.append(("toDate()", """
var d = toDate("2026-08-12T06:00:00Z")
return d
""", "date-call", False))


# --- DELETE needs a WHERE ----------------------------------------------------
CASES.append(("DELETE with no WHERE", """
DELETE com.atlas.health.Item
return {}
""", "delete-no-where", True))


CASES.append(("DELETE with the always-true predicate", """
DELETE com.atlas.health.Item WHERE ars_createdAt != null
return {}
""", "delete-no-where", False))


# --- duplicate keys ----------------------------------------------------------
CASES.append(("cover table with a key written three times", """
var coverByItem = {
    "ITM-02": 61.0,
    "ITM-01": 520.0,
    "ITM-02": 505.0,
    "ITM-02": 698.0
}
return coverByItem
""", "duplicate-key", True))


CASES.append(("same key at different nesting depths", """
var cfg = {
    name: "outer",
    inner: {name: "inner"},
    other: {name: "another"}
}
return cfg
""", "duplicate-key", False))


# --- unquoted hyphenated key -------------------------------------------------
CASES.append(("profile id used as a bare key", """
var byProfile = {
    PRF-CLINICAL: {items: []},
    PRF-FOODBEV: {items: []}
}
return byProfile
""", "unquoted-key", True))


CASES.append(("the same keys, quoted", """
var byProfile = {
    "PRF-CLINICAL": {items: []},
    "PRF-FOODBEV": {items: []}
}
return byProfile
""", "unquoted-key", False))


# --- name and package --------------------------------------------------------
CASES.append(("declares a different name than its path", """
return {}
""", "name-mismatch", True, "Svc.other"))


CASES.append(("declares the name its path implies", """
return {}
""", "name-mismatch", False, "Svc.thing"))


CASES.append(("no package line", """
return {}
""", "no-package", True, "Svc.thing",
              "STATELESS PROCEDURE Svc.thing(): Object\n\n"))


# --- mojibake ----------------------------------------------------------------
CASES.append(("em-dash stored double-decoded", u"""
var note = "cold chain â€” excursion recorded"
return note
""", "mojibake", True))


CASES.append(("a clean string", """
var note = "cold chain excursion recorded"
return note
""", "mojibake", False))


# --- the false positives found by running against unseen codebases -----------
# Every case below is correct code from a real Vantiq project that an earlier
# version of these rules flagged. Together they were 138 findings across three
# namespaces, all wrong. They are asserted silent so they cannot come back.

CASES.append(("return inside a closure is correct, not the trap", """
var ids = things.map(t -> {
    var id = t.id
    return id
})
return ids
""", "indented-return", False))


CASES.append(("date() with three arguments is a real VAIL function", """
var elapsed = (date(now(), "date", "epochMilliseconds") - started)
return elapsed
""", "date-call", False))


CASES.append(("date() in a comment is not a call", """
// not date("2026-08-12T06:00:00Z"), which returns a String
var d = toDate("2026-08-12T06:00:00Z")
return d
""", "date-call", False))


CASES.append(("date() in a comment inside an open call is not a call", """
var d = pick(
    // not date(when), which returns a String
    toDate(when)
)
return d
""", "date-call", False))


CASES.append(("date() with a string first is the documented parse", """
var d = date("2022-05-08T10:00:00.000Z", "ISO", "date")
return d
""", "date-call", False))


CASES.append(("date() whose first argument is a call with commas", """
var d = date(pick(a, b), "date", "ISO")
return d
""", "date-call", False))


CASES.append(("date() with two arguments: undocumented, unobserved", """
var d = date(when, "ISO")
return d
""", "date-call", False))


CASES.append(("date(...) inside a string is not a call", """
var hint = "use date(x)"
return hint
""", "date-call", False))


CASES.append(("a method called date is not the builtin", """
var d = row.date(when)
return d
""", "date-call", False))


CASES.append(("a procedure named date declares, and calls nothing", """
return when
""", "date-call", False, "date",
    "package com.atlas.health\n\nPROCEDURE date(when String): Object\n\n"))


CASES.append(("date() with no argument", """
var d = date()
return d
""", "date-call", True))


CASES.append(("date(x) with a field, the same mistake with no literal", """
var d = date(order.dueAt)
return d
""", "date-call", True))


CASES.append(("date(x) across lines", """
var d = date(
    order.dueAt
)
return d
""", "date-call", True))


CASES.append(("date(x) of a call with commas is still one argument", """
var d = date(pick(a, b))
return d
""", "date-call", True))


CASES.append(("date(x) of a list is still one argument", """
var d = date([a, b])
return d
""", "date-call", True))


CASES.append(("date(x) of a map is still one argument", """
var d = date({at: a, by: b})
return d
""", "date-call", True))


CASES.append(("a comma inside date()'s string is not a second argument", """
var d = date("August 12, 2026")
return d
""", "date-call", True))


CASES.append(("a bracket inside date()'s string does not hide the close", """
var d = date("(")
var other = pick(a, b)
return d
""", "date-call", True))


CASES.append(("a ternary branch is not an object key", """
var row = {
    dealerName: dealer == null ? null : dealer.name,
    region: dealer == null ? null : dealer.region,
    score: dealer == null ? null : dealer.score
}
return row
""", "duplicate-key", False))


CASES.append(("a dotted path before a colon is not a key", """
var out = {
    claimId: claim.claimId, dealerCode: claim.dealerCode,
    dealerName: dealer == null ? claim.dealerCode : dealer.name
}
return out
""", "duplicate-key", False))


CASES.append(("a genuine duplicate key is still caught", """
var m = {
    "ITM-02": 61.0,
    "ITM-02": 698.0
}
return m
""", "duplicate-key", True))


CASES.append(("if/else inside a => closure is correct", """
var result = Checkpoint.compute(rootEventId, (id, current) => {
    var checkpoint = {}
    if (checkpoint.isEmpty()) {
        return null
    } else {
        return checkpoint
    }
})
return result
""", "indented-return", False))


# Declaration forms seen in the wild. The modifier list is OPEN, and every form
# below was reported as "no PROCEDURE declaration found" by an earlier pattern
# that enumerated modifiers: 26 findings across three projects, all of them the
# pattern's ignorance rather than a defect.
DECL_FORMS = [
    ("uppercase modifiers", """package p

PRIVATE STATELESS PROCEDURE Svc.thing(): Object

"""),
    ("lowercase modifiers", """package p

stateless private PROCEDURE Svc.thing(event) HIDDEN

"""),
    ("multi partition", """package p

PRIVATE MULTI PARTITION PROCEDURE Svc.thing()

"""),
    ("no modifiers", """package p

PROCEDURE Svc.thing(): Object

"""),
]


for _label, _head in DECL_FORMS:
    CASES.append(("declaration parsed: " + _label, """
return {}
""", "no-signature", False, "Svc.thing", _head))


# ---------------------------------------------------------------------------
# Pooled professional-services learnings, 2026-09. Each pair is the failure one
# of the three audits recorded, and the near-miss it must not be confused with.
# The near-miss is the important half: most of these traps are one character
# away from the correct form.
# ---------------------------------------------------------------------------

RULE_HEAD = ""          # rules carry no package line and no PROCEDURE


PKG_RULE_HEAD = "package demo.eda\n\n"


# --- PS-02: a package line in a topic-triggered rule kills the binding --------
CASES.append(("topic rule with a package line", """
RULE SimulatorService_onTick
WHEN EVENT OCCURS ON "/demo/eda/simTick" AS event
var x = event.value
""", "rule-topic-package", True, None, PKG_RULE_HEAD))


CASES.append(("topic rule with no package line", """
RULE SimulatorService_onTick
WHEN EVENT OCCURS ON "/demo/eda/simTick" AS event
var x = event.value
""", "rule-topic-package", False, None, RULE_HEAD))


CASES.append(("packaged rule on a SERVICE event is unaffected", """
RULE IngestService_onRaw
WHEN EVENT OCCURS ON "demo.eda.IngestService/rawReading" AS event
var x = event.value
""", "rule-topic-package", False, None, PKG_RULE_HEAD))


# AR-N22, verified on 1.45 by a shipped asset whose packaged rules bind all
# three. Each was flagged as PS-02's prepended path before.
CASES.append(("packaged rule on a /services/ event path is unaffected (AR-N22)", """
RULE onRequest
WHEN EVENT OCCURS ON "/services/demo.eda.IngestService/rawReading" AS event
var x = event.value
""", "rule-topic-package", False, None, PKG_RULE_HEAD))


CASES.append(("packaged rule on a source's events is unaffected (AR-N22)", """
RULE onMail
WHEN EVENT OCCURS ON "/sources/demo.eda.Mailbox" AS event
var x = event.value
""", "rule-topic-package", False, None, PKG_RULE_HEAD))


CASES.append(("a dotted topic is already qualified, and is not moved (AR-N22)", """
RULE onWait
WHEN EVENT OCCURS ON "/topics/io.vantiq/services/Callback/demo_waits" AS event
var x = event.value
""", "rule-topic-package", False, None, PKG_RULE_HEAD))


# --- NR-18: an unqualified topic is prefixed with the file's package ---------
CASES.append(("publish to a topic with no import", """
PUBLISH {tick: 1} TO TOPIC "/missiledefense/tick"
return true
""", "unimported-topic", True))


IMPORTED_HEAD = ("package com.atlas.health\n\n"
                 'import topic "/missiledefense/tick"\n\n'
                 "STATELESS PROCEDURE Svc.thing(): Object\n\n")


CASES.append(("publish to a topic that is imported", """
PUBLISH {tick: 1} TO TOPIC "/missiledefense/tick"
return true
""", "unimported-topic", False, "Svc.thing", IMPORTED_HEAD))


# 11 of these in the Logistics demo, shipping and working: the path already
# carries the package, so it cannot be prefixed into the wrong place.
CASES.append(("a topic path that already carries its own package", """
PUBLISH event TO TOPIC "/com.atlas.health.Agents.FleetMonitoring/tasks/x"
return true
""", "unimported-topic", False))


# --- NR-17: an unqualified system service resolves into the package ----------
CASES.append(("Notification called from a packaged file", """
Notification.sendPayloadToAll("app", {msg: "hi"})
return true
""", "unimported-system-service", True))


IMPORT_SVC_HEAD = ("package com.atlas.health\n\n"
                   "import service Notification\n\n"
                   "STATELESS PROCEDURE Svc.thing(): Object\n\n")


CASES.append(("Notification with import service", """
Notification.sendPayloadToAll("app", {msg: "hi"})
return true
""", "unimported-system-service", False, "Svc.thing", IMPORT_SVC_HEAD))


# --- NR-07: a bare Array parameter is a missing custom type ------------------
BARE_ARRAY = ("package com.atlas.health\n\n"
              "STATELESS PROCEDURE Svc.thing(bareKeys Array): Object\n\n")


CASES.append(("parameter declared as bare Array", """
return bareKeys
""", "bare-array-type", True, "Svc.thing", BARE_ARRAY))


TYPED_ARRAY = ("package com.atlas.health\n\n"
               "STATELESS PROCEDURE Svc.thing(bareKeys String Array): Object\n\n")


CASES.append(("parameter with an element type", """
return bareKeys
""", "bare-array-type", False, "Svc.thing", TYPED_ARRAY))


# --- NR-08: modifiers are only legal on service procedures -------------------
STANDALONE_MOD = "package com.atlas.health\n\nSTATELESS PROCEDURE probeDateMath(): Object\n\n"


CASES.append(("stateless on a standalone procedure", """
return 1
""", "modifier-on-standalone", True, "probeDateMath", STANDALONE_MOD))


STANDALONE_PLAIN = "package com.atlas.health\n\nPROCEDURE probeDateMath(): Object\n\n"


CASES.append(("standalone procedure with no modifier", """
return 1
""", "modifier-on-standalone", False, "probeDateMath", STANDALONE_PLAIN))


CASES.append(("stateless on a SERVICE procedure is correct", """
return 1
""", "modifier-on-standalone", False))


# --- NR-09 / PS-04: a DateTime is a java.time.Instant ------------------------
CASES.append(("minusMinutes on a DateTime", """
var cutoff = now().minusMinutes(10)
return cutoff
""", "instant-method", True))


CASES.append(("minusSeconds and toEpochMilli are real Instant methods", """
var cutoff = now().minusSeconds(600)
var ms = now().toEpochMilli()
return {cutoff: cutoff, ms: ms}
""", "instant-method", False))


CASES.append(("toInteger(now())", """
var ms = toInteger(now())
return ms
""", "instant-method", True))


# --- PS-04 / DM-05: builtins that do not exist -------------------------------
CASES.append(("dateDiff, which resolves into the package", """
var gap = dateDiff(a, b)
return gap
""", "missing-builtin", True))


CASES.append(("millisecond arithmetic instead of dateDiff", """
var gap = (toDate(a).toEpochMilli() - toDate(b).toEpochMilli())
return gap
""", "missing-builtin", False))


CASES.append(("Base64.encode, one of the four wrong spellings", """
var h = Base64.encode(raw)
return h
""", "missing-builtin", True))


CASES.append(("Encode.base64, the one that exists", """
var h = Encode.base64(raw)
return h
""", "missing-builtin", False))


# SC-A18 and PS-03: both compile, and neither exists in a form that runs.
CASES.append(("Object.keys(), which VAIL does not have", """
var names = Object.keys(profile)
return names
""", "missing-builtin", True))


CASES.append(("Object.clone() and keySet(), which it does", """
var copy = Object.clone(profile)
return copy.keySet()
""", "missing-builtin", False))


CASES.append(("a bare random()", """
var jitter = random(1000)
return jitter
""", "missing-builtin", True))


CASES.append(("Math.random(min, max)", """
var jitter = Math.random(0, 1000)
return jitter
""", "missing-builtin", False))


# --- DM-04: exception() is Java MessageFormat --------------------------------
CASES.append(("exception with a bare {} placeholder", """
exception("io.atlas.refused", "cannot do this operation ({}).", [name])
return false
""", "exception-placeholder", True))


CASES.append(("exception with a positional {0}", """
exception("io.atlas.refused", "cannot do this operation ({0}).", [name])
return false
""", "exception-placeholder", False))


CASES.append(("log.error legitimately uses {}", """
log.error("could not reach {}", [host])
return false
""", "exception-placeholder", False))


# --- DM-10: the third rule deliberately NOT written --------------------------
# DM-10 says `updateAndGet` does not exist. The sweep found 11 uses of it in the
# Retail demo's shipping code, so it exists on some versions and DM-10's own fix
# line concedes the version dependence. A static check cannot know the version.
CASES.append(("updateAndGet is NOT flagged (DM-10 is version-specific)", """
Bogus.updateAndGet((prev) => { return cnt })
return true
""", "concurrent-api", False))


# --- NR-12: a method call in WHERE binds as a procedure path -----------------
CASES.append(("contains() inside a WHERE clause", """
var rows = SELECT * FROM com.atlas.health.Item WHERE memberName.contains("x")
return rows
""", "where-method-call", True))


CASES.append(("equality in WHERE, filtering afterwards", """
var rows = SELECT * FROM com.atlas.health.Item WHERE memberName == needle
return rows
""", "where-method-call", False))


CASES.append(("the raw document form with $regex is the substring search", """
var rows = SELECT * FROM com.atlas.health.Item WITH where = {memberName: {"$regex": needle}}
return rows
""", "where-method-call", False))


# `WHERE` matched this property path in the Retail demo and reported a
# correct ternary as a bad query.
CASES.append(("a variable named `where` is not a WHERE clause", """
var target = "x"
var where = target.trim()
where = where.trim()
return where
""", "where-method-call", False))


CASES.append(("a property named `where` is not the WHERE keyword", """
var whereStore = pre.where.storeId != null ? SimulationEngine.evalTemplate(pre.where.storeId) : null
return whereStore
""", "where-method-call", False))


# --- DF-02: a ternary in WHERE stops the procedure generating ----------------
CASES.append(("a ternary inside a WHERE clause", """
var sub = SELECT ONE assetId FROM com.atlas.health.Asset WHERE assetType == (plat != null ? plat.assetType : "uas")
return sub
""", "where-ternary", True))


CASES.append(("the ternary hoisted into a variable before the query", """
var wanted = plat != null ? plat.assetType : "uas"
var sub = SELECT ONE assetId FROM com.atlas.health.Asset WHERE assetType == wanted
return sub
""", "where-ternary", False))


# --- NR-22: two $ operator keys on one object collapse -----------------------
CASES.append(("a $gte and $lte range on one object", """
var q = {bookdate: {"$gte": start, "$lte": end}}
return q
""", "dollar-operator-collapse", True))


CASES.append(("the same range as an $and of single-operator objects", """
var q = {"$and": [{bookdate: {"$gte": start}}, {bookdate: {"$lte": end}}]}
return q
""", "dollar-operator-collapse", False))


# --- DM-01: FROM SOURCE is a compile-time literal ----------------------------
SRC_HEAD = ("package com.atlas.health\n\n"
            "STATELESS PROCEDURE Svc.thing(srcName String): Object\n\n")


CASES.append(("FROM SOURCE naming a parameter", """
var row = SELECT ONE FROM SOURCE srcName
return row
""", "dynamic-source", True, "Svc.thing", SRC_HEAD))


CASES.append(("FROM SOURCE naming a real source", """
var row = SELECT ONE FROM SOURCE AtlasRemote
return row
""", "dynamic-source", False, "Svc.thing", SRC_HEAD))


# --- NR-05 / PS-05: reserved words as PARAMETER names ------------------------
MAP_PARAM = ("package com.atlas.health\n\n"
             "STATELESS PROCEDURE Svc.thing(map Object): Object\n\n")


CASES.append(("a parameter named map", """
return 1
""", "reserved-var", True, "Svc.thing", MAP_PARAM))


KEYMAP_PARAM = ("package com.atlas.health\n\n"
                "STATELESS PROCEDURE Svc.thing(keyMap Object): Object\n\n")


CASES.append(("a parameter named keyMap", """
return 1
""", "reserved-var", False, "Svc.thing", KEYMAP_PARAM))


# PS-05 said `state` was reserved. A sweep over seven demos found `var state`
# 68 times and `state` as a PARAMETER twice, all of it in shipping code that
# works, so the entry did not survive. Both forms are asserted silent.
STATE_PARAM = ("package com.atlas.health\n\n"
               "STATELESS PROCEDURE Svc.thing(state Object): Object\n\n")


CASES.append(("a parameter named state is NOT flagged (PS-05 disproved)", """
return 1
""", "reserved-var", False, "Svc.thing", STATE_PARAM))


CASES.append(("`var state` is NOT flagged (68 uses in shipping code)", """
var state = {patient: pt}
return state
""", "reserved-var", False))


# --- the second rule deliberately NOT written --------------------------------
# DM-03 says `->` never compiles. A rule flagging it fired on the asserted-
# silent closure case above, which is real shipping code, and the entry did not
# survive going back to its evidence. This asserts the silence directly so the
# rule cannot be reintroduced without this case going red.
CASES.append(("`->` is NOT flagged (DM-03 did not survive its evidence)", """
var ids = things.map(t -> {
    var id = t.id
    return id
})
return ids
""", "arrow-lambda", False))


# ---------------------------------------------------------------------------
# NC, added 2026-09. A fourth audit, weighted toward what the platform's own
# bundled documentation shows that the real compiler then rejects. Every claim
# below was checked against the 1,757-file corpus before it became a rule:
# `END` 0 occurrences, `PUBLIC` 0, `INSERT {` 0, colon-less return types 0.
# ---------------------------------------------------------------------------

# --- NC-01: the colon, and the END ------------------------------------------
NO_COLON = ("package com.atlas.health\n\n"
            "STATELESS PROCEDURE Svc.thing(id String) Object\n\n")


CASES.append(("return type with no colon", """
return {}
""", "missing-return-colon", True, "Svc.thing", NO_COLON))


CASES.append(("return type with a colon", """
return {}
""", "missing-return-colon", False))


# `HIDDEN` is a declaration modifier, not a return type. 12 in the corpus.
HIDDEN_DECL = ("package com.atlas.health\n\n"
               "PROCEDURE Svc.thing(id String) HIDDEN WITH ars_dependentResource=true\n\n")


CASES.append(("HIDDEN after the params is not a return type", """
return {}
""", "missing-return-colon", False, "Svc.thing", HIDDEN_DECL))


CASES.append(("a trailing END terminator", """
var found = 1
return found
END
""", "end-terminator", True))


CASES.append(("no END terminator", """
var found = 1
return found
""", "end-terminator", False))


# --- NC-02: PUBLIC is not a modifier, PRIVATE is ----------------------------
PUBLIC_DECL = ("package com.atlas.health\n\n"
               "PUBLIC PROCEDURE Svc.thing(): String\n\n")


CASES.append(("PUBLIC as a visibility modifier", """
return "pong"
""", "public-modifier", True, "Svc.thing", PUBLIC_DECL))


# NC-02 guesses PRIVATE fails too. It does not: 820 uses in the demo corpus,
# and private-cross-service exists because the platform enforces it.
PRIVATE_DECL = ("package com.atlas.health\n\n"
                "PRIVATE STATELESS PROCEDURE Svc.thing(): String\n\n")


CASES.append(("PRIVATE is NOT flagged (820 uses in shipping code)", """
return "pong"
""", "public-modifier", False, "Svc.thing", PRIVATE_DECL))


# --- NC-04: Array and void in the return position ---------------------------
RET_ARRAY = ("package com.atlas.health\n\n"
             "STATELESS PROCEDURE Svc.thing(): Array\n\n")


CASES.append(("Array as a return type", """
return []
""", "bare-array-type", True, "Svc.thing", RET_ARRAY))


RET_OBJECT = ("package com.atlas.health\n\n"
              "STATELESS PROCEDURE Svc.thing(): Object\n\n")


CASES.append(("Object as a return type is fine", """
return []
""", "bare-array-type", False, "Svc.thing", RET_OBJECT))


# --- NC-07: the INSERT object literal ---------------------------------------
CASES.append(("INSERT with an object literal", """
INSERT {sensorId: targetSensorId, status: "open"} INTO com.atlas.health.Alert
return true
""", "insert-object-literal", True))


CASES.append(("INSERT in the call form", """
INSERT com.atlas.health.Alert(sensorId: targetSensorId, status: "open")
return true
""", "insert-object-literal", False))


# --- NC-05: the WHEN payload is not implicitly `event` ----------------------
CASES.append(("a WHEN with no alias whose body reads event.", """
RULE IngestTemperatureReading
WHEN MESSAGE ARRIVES FROM TemperatureSensorSource

var payload = event.message
""", "when-alias", True, None, RULE_HEAD))


CASES.append(("the same WHEN with AS event", """
RULE IngestTemperatureReading
WHEN MESSAGE ARRIVES FROM TemperatureSensorSource AS event

var payload = event.message
""", "when-alias", False, None, RULE_HEAD))


CASES.append(("a rule that never dereferences the payload", """
RULE Heartbeat
WHEN MESSAGE ARRIVES FROM TemperatureSensorSource

var n = 1
""", "when-alias", False, None, RULE_HEAD))


# --- PS-01: a rule's name cannot contain a dot --------------------------------
CASES.append(("a rule named Service.handler", """
RULE AlertService.onAnomaly
WHEN EVENT OCCURS ON "demo.eda.AlertService/anomaly" AS event
var x = event.value
""", "rule-name-dot", True, None, RULE_HEAD))


CASES.append(("Service_handler, with the dotted path in the WHEN", """
RULE AlertService_onAnomaly
WHEN EVENT OCCURS ON "demo.eda.AlertService/anomaly" AS event
var x = event.value
""", "rule-name-dot", False, None, RULE_HEAD))


# --- NR-19: a topic event has `value`, not `newValue` -------------------------
CASES.append(("event.newValue in a topic-triggered rule", """
RULE onReading
WHEN EVENT OCCURS ON "/topics/demo/readings" AS event
var reading = event.newValue
""", "topic-new-value", True, None, RULE_HEAD))


CASES.append(("event.value in a topic-triggered rule", """
RULE onReading
WHEN EVENT OCCURS ON "/topics/demo/readings" AS event
var reading = event.value
""", "topic-new-value", False, None, RULE_HEAD))


# The form the platform generates for agents: the alias is reassigned to the
# payload, and a field of the payload may be called anything.
CASES.append(("newValue read after the alias is reassigned to the payload", """
RULE onReading
WHEN EVENT OCCURS ON "/topics/demo/readings" AS event
event = event.value
var reading = event.newValue
""", "topic-new-value", False, None, RULE_HEAD))


CASES.append(("newValue on a type's update event is correct", """
RULE onTicketChange
WHEN EVENT OCCURS ON "/types/demo.Ticket/update" AS event
var after = event.newValue
""", "topic-new-value", False, None, RULE_HEAD))


def blanking_cases():
    """The two incidents that motivated source.blank, as direct assertions."""
    out = []

    # An odd number of quotes inside a comment must not desynchronise the
    # matcher for the code that follows it.
    src = ('// the "vital" class matters, and one stray " here\n'
           'var x = {clinicalUse: "a note"}\n')
    b = blank(src)
    out.append(("comment with an odd quote does not swallow following code",
                "clinicalUse" in b and "vital" not in b and "a note" not in b))

    # A rule must never match inside a string literal.
    src2 = 'var a = "for (it in things)"\nvar b = 1\n'
    fired = [f for f in check_text(HEAD + src2, "Svc.thing") if f.rule == "groovy-it"]
    out.append(("a rule does not fire on its own example inside a string", not fired))

    # Length and line numbers must survive blanking.
    src3 = 'var a = 1  // c\nvar b = "x\\ny"\nvar c = 3\n'
    out.append(("blank preserves length", len(blank(src3)) == len(src3)))
    out.append(("blank preserves line count",
                blank(src3).count("\n") == src3.count("\n")))

    # Block comments: the one branch of blank() no case reached. Code is often
    # commented out this way, and a rule firing inside it - or on the wrong
    # line after it - would be wrong in a way every rule shares.
    loop = "var i = 0\nwhile (i < 3) {\n    i = i + 1\n}\n"
    commented = HEAD + "/*\n" + loop + "*/\nreturn 1\n"
    out.append(("a rule does not fire on code inside a /* */ block",
                not [f for f in check_text(commented, "Svc.thing") if f.rule == "while-loop"]))
    after = HEAD + "/* one\n   two\n   three */\n" + loop + "return i\n"
    lines = [f.line for f in check_text(after, "Svc.thing") if f.rule == "while-loop"]
    want = after.split("\n").index("while (i < 3) {") + 1
    out.append(("after a block comment, a finding reports the right line (%s)" % lines,
                lines == [want]))
    b4 = blank('/* a "quote and // a slash */ var x = "/* not a comment */"\n')
    out.append(("a block comment hides quotes and //; /* inside a string is not a comment",
                "var x =" in b4 and "quote" not in b4 and "not a comment" not in b4
                and "slash" not in b4))
    open_ended = "var a = 1\n/* never closed\nwhile (true) {}\n"
    b5 = blank(open_ended)
    out.append(("an unterminated /* blanks to the end, keeping length and lines",
                "var a = 1" in b5 and "while" not in b5 and len(b5) == len(open_ended)
                and b5.count("\n") == open_ended.count("\n")))
    # Blanking empties a string argument, so `date("...")` read as `date()` too.
    once = [f for f in check_text(HEAD + 'var d = date("2026-08-12T06:00:00Z")\nreturn d\n')
            if f.rule == "date-call"]
    out.append(("one `date(\"...\")` is one finding, though blanked it looks like `date()`",
                len(once) == 1))
    return out


# --- 1.45: an unqualified system resource compiles and fails at runtime -----

CASES.append(("SELECT FROM llms, unqualified (AR-F08)", """
var l = SELECT ONE FROM llms WHERE name == "x"
return l
""", "unqualified-system-resource", True))


CASES.append(("the same SELECT, qualified", """
var l = SELECT ONE FROM system.llms WHERE name == "x"
return l
""", "unqualified-system-resource", False))


CASES.append(("a fully qualified user type is not a system resource", """
var r = SELECT ONE FROM com.acme.notify.DeliveryLog WHERE id == "x"
return r
""", "unqualified-system-resource", False))


CASES.append(("UPSERT mcpservers, unqualified", """
UPSERT mcpservers({name: "s"})
return 1
""", "unqualified-system-resource", True))


CASES.append(("DELETE system.mcpservers is left alone", """
DELETE system.mcpservers WHERE name == "s"
return 1
""", "unqualified-system-resource", False))


# --- 1.45: a null field in an MCP server definition -------------------------

CASES.append(("a null field written into an MCP server (AR-B05)", """
var def = {name: "s", toolPrefix: null}
UPSERT system.mcpservers(def)
return 1
""", "mcpserver-null", True))


CASES.append(("an == null comparison in the same file is not a null field", """
var def = {name: "s"}
if (def.name == null) {
    def.name = "fallback"
}
UPSERT system.mcpservers(def)
return 1
""", "mcpserver-null", False))


CASES.append(("a null field in a file that writes no MCP server", """
var def = {name: "s", toolPrefix: null}
return def
""", "mcpserver-null", False))


CASES.append(("a file with no PROCEDURE declaration at all", """
var x = 1
return x
""", "no-signature", True, "Svc.thing", "package com.atlas.health\n\n"))


CASES.append(("the null branch of a ternary is not a null field", """
var p = opts.prefix != null ? opts.prefix : null
var def = {name: "s"}
UPSERT system.mcpservers(def)
return p
""", "mcpserver-null", False))


# The exporter writes `PACKAGE`. A case-sensitive package test - the mistake
# behind 67 false findings once already - made the 1.45 rule silent on every
# exported tree.
EXPORTED_HEAD = "PACKAGE com.atlas.health\n\nSTATELESS PROCEDURE Svc.thing(): Object\n\n"


CASES.append(("an exporter's upper-case PACKAGE line counts (AR-F08)", """
var l = SELECT ONE FROM llms WHERE name == "x"
return l
""", "unqualified-system-resource", True, "Svc.thing", EXPORTED_HEAD))


CASES.append(("lower-case keywords still find a bare system resource", """
var l = select one from llms where name == "x"
return l
""", "unqualified-system-resource", True))


CASES.append(("a packaged type of your own called Projects is not system.projects", """
var r = SELECT ONE FROM Projects WHERE projectId == "x"
return r
""", "unqualified-system-resource", False))


def cross_file_case():
    files = {
        "src/procedures/Simulation/profileCatalog.vail":
            "package com.atlas.health\n\n"
            "PRIVATE STATELESS PROCEDURE Simulation.profileCatalog(): Object\n\nreturn {}\n",
        "src/procedures/ApiGateway/submitCommand.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE ApiGateway.submitCommand(): Object\n\n"
            "var cat = Simulation.profileCatalog()\nreturn cat\n",
        "src/procedures/Simulation/seedNetwork.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE Simulation.seedNetwork(): Object\n\n"
            "var cat = Simulation.profileCatalog()\nreturn cat\n",
    }
    found = cross_file(files)
    priv = [(p, f) for p, f in found if f.rule == "private-cross-service"]
    caller_flagged = any("submitCommand" in p for p, _f in priv)
    sibling_quiet = not any("seedNetwork" in p for p, _f in priv)
    out = [("private procedure called from another service is flagged", caller_flagged),
           ("the owning service calling its own private is not flagged", sibling_quiet)]

    # NR-03. Chaining onto a PROCEDURE invocation is a compile error; chaining
    # onto a builtin is not. The whole precision of this check is knowing which
    # names are procedures, which is why it lives here and not in check_text.
    chain = {
        "src/procedures/Reports/stripPrefix.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE Reports.stripPrefix(s String): String\n\nreturn s\n",
        "src/procedures/Reports/ingest.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE Reports.ingest(): Object\n\n"
            "var failedId = Hash.md5(report.filename).encodeHex().toString()\n"
            "return failedId\n",
        "src/procedures/Reports/split.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE Reports.split(): Object\n\n"
            "var failedHash = Hash.md5(report.filename)\n"
            "var failedId = failedHash.encodeHex().toString()\n"
            "return failedId\n",
        "src/procedures/Reports/plain.vail":
            "package com.atlas.health\n\n"
            "STATELESS PROCEDURE Reports.plain(): Object\n\n"
            "var t = Math.abs(delta).toString()\nreturn t\n",
    }
    hits = [p for p, f in cross_file(chain) if f.rule == "chained-procedure-call"]
    out.append(("a method chained onto a procedure invocation is flagged",
                any("ingest" in p for p in hits)))
    out.append(("the same call split across two statements is not",
                not any("split" in p for p in hits)))
    out.append(("chaining onto a builtin that is not a known procedure is not",
                not any("plain" in p for p in hits)))
    # AR-B7, 1.45: two private procedures of one service nested in one
    # expression. The controls that matter are the negatives - the same
    # nesting where one of them is public is legal, and so is nesting across
    # services.
    nested = {
        "procedures/com/acme/notify/Hub_attempt.vail":
            "package com.acme.notify\n\n"
            "PRIVATE STATELESS PROCEDURE Hub.attempt(x Object): Object\n\nreturn x\n",
        "procedures/com/acme/notify/Hub_summarize.vail":
            "package com.acme.notify\n\n"
            "PRIVATE STATELESS PROCEDURE Hub.summarize(x Object): Object\n\nreturn x\n",
        "procedures/com/acme/notify/Hub_report.vail":
            "package com.acme.notify\n\n"
            "STATELESS PROCEDURE Hub.report(x Object): Object\n\nreturn x\n",
        "procedures/com/acme/notify/Hub_send.vail":
            "package com.acme.notify\n\n"
            "STATELESS PROCEDURE Hub.send(x Object): Object\n\n"
            "return Hub.summarize(Hub.attempt(x))\n",
        "procedures/com/acme/notify/Hub_sendOk.vail":
            "package com.acme.notify\n\n"
            "STATELESS PROCEDURE Hub.sendOk(x Object): Object\n\n"
            "var r = Hub.attempt(x)\nreturn Hub.summarize(r)\n",
        "procedures/com/acme/notify/Hub_sendPublic.vail":
            "package com.acme.notify\n\n"
            "STATELESS PROCEDURE Hub.sendPublic(x Object): Object\n\n"
            "return Hub.report(Hub.attempt(x))\n",
    }
    nf = [(p, f) for p, f in cross_file(nested) if f.rule == "nested-private-call"]
    flagged = set(os.path.basename(p) for p, _f in nf)
    out.append(("two private calls nested in one expression are flagged (AR-B07)",
                "Hub_send.vail" in flagged))
    out.append(("the same pair in two statements is not flagged",
                "Hub_sendOk.vail" not in flagged))
    out.append(("nesting a private call inside a PUBLIC one is not flagged",
                "Hub_sendPublic.vail" not in flagged))

    return out


def tree_cases():
    """check_tree against the layouts that actually exist on disk.

    These are not hypothetical. Run over seven demos, check_tree reported 520
    findings and 474 of them - 91% - were its own assumptions: 407 name
    mismatches because only one directory layout was supported, and 67 missing
    package declarations because the rule matched `package` case-sensitively
    while the platform's exporter writes `PACKAGE`. After these, 32.
    """
    import shutil
    import tempfile
    from ..lint import check_tree
    root = tempfile.mkdtemp()
    try:
        def w(rel, body):
            p = os.path.join(root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            io.open(p, "w", encoding="utf-8").write(body)
            return p

        # Layout A, hand-maintained: <Service>/<operation>.vail
        w("src/procedures/BedCapacityAgent/placePatient.vail",
          "package com.atlas.health\n\n"
          "stateless PROCEDURE BedCapacityAgent.placePatient(): Object\n\nreturn {}\n")
        # Layout B, the Vantiq exporter: <pkg dirs>/<Service>_<operation>.vail
        w("export/procedures/com/atlas/health/BedCapacityAgent_findBed.vail",
          "PACKAGE com.atlas.health\n\n"
          "stateless PROCEDURE BedCapacityAgent.findBed(): Object\n\nreturn {}\n")
        # Layout B with an underscore in the OPERATION as well.
        w("export/procedures/com/atlas/health/IsrAgent_a2a_dispatchPlan.vail",
          "PACKAGE com.atlas.health\n\n"
          "PRIVATE STATELESS PROCEDURE IsrAgent.a2a_dispatchPlan(): Object\n\nreturn {}\n")
        # Genuinely wrong: declares something neither reading allows.
        w("src/procedures/BedCapacityAgent/relieveCapacity.vail",
          "package com.atlas.health\n\n"
          "stateless PROCEDURE SomethingElse.notThis(): Object\n\nreturn {}\n")
        # Platform-generated: nobody can edit it, so it is not linted.
        w("export/procedures/com/atlas/health/Agent_a2a_bridge.vail",
          "PACKAGE com.atlas.health\n\n"
          "/**\n * GENERATED -- DO NOT EDIT\n */\n"
          "PRIVATE STATELESS PROCEDURE WrongName.whatever(): Object\n\nreturn {}\n")

        res = check_tree(root)
        rules = dict((os.path.basename(p), [f.rule for f in fs])
                     for p, fs in res.items())
        out = [
            ("layout A: <Service>/<operation>.vail is accepted",
             "placePatient.vail" not in rules),
            ("layout B: the Vantiq export layout is accepted",
             "BedCapacityAgent_findBed.vail" not in rules),
            ("layout B: an underscore in the operation still resolves",
             "IsrAgent_a2a_dispatchPlan.vail" not in rules),
            ("uppercase PACKAGE counts as a package declaration",
             not any("no-package" in v for v in rules.values())),
            ("a name matching NEITHER layout is still flagged",
             "name-mismatch" in rules.get("relieveCapacity.vail", [])),
            ("a GENERATED -- DO NOT EDIT file is not linted at all",
             "Agent_a2a_bridge.vail" not in rules),
        ]

        # AR-N08 against PS-02, settled at tree level. A packaged rule
        # binding "/topics/retry" really binds /<package>/retry, which is a
        # defect only if nobody publishes there. The shipped asset that does
        # this publishes to the qualified path, and the single-file version
        # of the rule flagged it: a rule firing on working code.
        topic_root = tempfile.mkdtemp()
        try:
            def wt(rel, lines):
                path = os.path.join(topic_root, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                io.open(path, "w", encoding="utf-8").write("\n".join(lines))

            retry_rule = ["package com.acme.notify.Hub", "", "RULE RetryDue",
                          'WHEN EVENT OCCURS ON "/topics/retry" AS retryEvent',
                          "", "var id = retryEvent.value.deliveryId", ""]
            publisher = ["package com.acme.notify", "",
                         "PRIVATE STATELESS PROCEDURE Hub.attempt(id String): Object",
                         "",
                         'PUBLISH {deliveryId: id} TO TOPIC "/com.acme.notify.Hub/retry'
                         '" SCHEDULE {interval: 30000}',
                         "return {ok: true}", ""]
            wt(os.path.join("rules", "com", "acme", "notify", "Hub",
                            "RetryDue.vail"), retry_rule)
            pub_path = os.path.join("procedures", "com", "acme", "notify",
                                    "Hub_attempt.vail")
            wt(pub_path, publisher)
            out.append((
                "a packaged rule whose qualified topic IS published is not flagged",
                not any(f.rule == "rule-topic-package"
                        for fs in check_tree(topic_root).values() for f in fs)))

            os.remove(os.path.join(topic_root, pub_path))
            flagged = [f for fs in check_tree(topic_root).values() for f in fs
                       if f.rule == "rule-topic-package"]
            out.append(("the same rule with nothing publishing there is flagged",
                        len(flagged) == 1 and flagged[0].note == "AR-N08"))
            out.append(("and it names the path the binding actually moved to",
                        bool(flagged)
                        and "/com.acme.notify.Hub/retry" in flagged[0].message))

            # A LONGER path is a different topic. A substring test counted
            # /<pkg>/retryDelivery as naming /<pkg>/retry.
            wt(pub_path, [line.replace("/retry", "/retryDelivery") for line in publisher])
            out.append(("a publisher to a longer path does not satisfy the binding",
                        any(f.rule == "rule-topic-package"
                            for fs in check_tree(topic_root).values() for f in fs)))
            os.remove(os.path.join(topic_root, pub_path))

            # The file alone, as the hooks see it: no tree to search, and its
            # comment names the real path.
            alone = check_text("// Consumers publish to /com.acme.notify.Hub/retry.\n"
                               + "\n".join(retry_rule), None)
            out.append(("a rule naming its real path is not flagged even on its own",
                        not any(f.rule == "rule-topic-package" for f in alone)))

            # An ingestion topic: the publisher is a CONSUMER, outside the tree
            # by design, and the rule names its real path. IntersectionTwin's
            # Readings rule is exactly this, and was flagged while working.
            wt(os.path.join("rules", "com", "acme", "notify", "Hub", "RetryDue.vail"),
               ["// Consumers publish readings to /com.acme.notify.Hub/retry."] + retry_rule)
            out.append(("a rule whose real topic is named for its consumers is not flagged",
                        not any(f.rule == "rule-topic-package"
                                for fs in check_tree(topic_root).values() for f in fs)))
            wt(os.path.join("rules", "com", "acme", "notify", "Hub", "RetryDue.vail"),
               retry_rule)

            # PS-02's own input: not a /topics/ path, so the package is
            # prepended whole and the binding resolves to nothing. No
            # publisher makes that correct, so suppression must not reach it.
            wt(os.path.join("rules", "com", "acme", "eda", "SimTick.vail"),
               ["package demo.eda", "", "RULE SimTick",
                'WHEN EVENT OCCURS ON "/demo/eda/simTick" AS event',
                "", "var v = event.value", ""])
            wt(os.path.join("procedures", "com", "acme", "eda", "Sim_emit.vail"),
               ["package demo.eda", "",
                "STATELESS PROCEDURE Sim.emit(): Object", "",
                'PUBLISH {t: 1} TO TOPIC "/demo.eda/demo/eda/simTick"',
                "return {ok: true}", ""])
            ps02 = [f for fs in check_tree(topic_root).values() for f in fs
                    if f.rule == "rule-topic-package" and f.note == "PS-02"]
            out.append(("a non-/topics path is still flagged, publisher or not",
                        len(ps02) == 1))
        finally:
            shutil.rmtree(topic_root, ignore_errors=True)
        return out
    finally:
        shutil.rmtree(root, ignore_errors=True)


def citation_cases():
    """Every note a finding prints is an id NOTES.md actually has.

    `vq.py check` prints `[note SC-A06]` beside a finding so the reader can look
    it up. Those values were once the original author's loose count of an
    unnumbered block, off by one from the sixth note on, and every rule added
    from the pooled learnings printed no note at all. Both are held here: a
    cited id must exist, and a rule that came from a recorded learning must
    cite it. The rules allowed to print none are structural checks with no
    single incident behind them.
    """
    import re as _re
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    notes = io.open(os.path.join(os.path.dirname(here), "NOTES.md"),
                    encoding="utf-8").read()
    ids = set(_re.findall(r"(?m)^(?:\| |- )([A-Z]{2}-[A-Z]?\d{2})\b", notes))
    structural = {"duplicate-key", "unquoted-key", "name-mismatch",
                  "no-package", "no-signature"}

    printed, uncited = set(), set()
    for c in CASES:
        name, body, rule, should_fire = c[:4]
        if not should_fire:
            continue
        expect = c[4] if len(c) > 4 else "Svc.thing"
        head = c[5] if len(c) > 5 else HEAD
        for f in check_text(head + body, expect):
            if f.rule != rule:
                continue
            if f.note:
                printed.add(f.note)
            elif rule not in structural:
                uncited.add(rule)

    written = set()
    for module in ("lint.py", "uilint.py", "assetcheck.py"):
        src = io.open(os.path.join(here, module), encoding="utf-8").read()
        written |= set(_re.findall(r'"((?:AR|DM|NC|NR|PS|SC|DF)-[A-Z]?\d{2})"', src))

    return [
        ("every note a lint finding prints is an id in NOTES.md",
         printed and printed <= ids),
        ("every rule from a recorded learning cites it (uncited: %s)"
         % (", ".join(sorted(uncited)) or "none"), not uncited),
        ("every id written into lint.py, uilint.py and assetcheck.py exists in NOTES.md "
         "(missing: %s)" % (", ".join(sorted(written - ids)) or "none"),
         written <= ids),
    ]


def _rule_results():
    """The single-rule cases, labelled with what fired when one fails."""
    for c in CASES:
        ok, name, rule, fired, unexpected = case(*c)
        label = "%-52s %s" % (name[:52], rule)
        if not ok:
            label += "  (fired: %s%s)" % (
                [f.rule for f in fired] or "nothing",
                (", collateral: %s" % unexpected) if unexpected else "")
        yield label, ok
