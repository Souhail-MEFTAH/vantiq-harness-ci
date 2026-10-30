# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""The console linter.
"""


def ui_cases():
    """NR-20 and PS-22: the same defect, found separately by two contributors."""
    from ..uilint import check_page
    out = []
    subscribing = ('const ws = new WebSocket(u);\n'
                   'ws.send(JSON.stringify({op: "subscribe", '
                   'resourceId: "/topics/triage/escalations"}))')
    fired = [f.rule for f in check_page(subscribing)]
    out.append(("a WebSocket subscription to a topic is flagged",
                "topic-subscription" in fired))

    crud = ('const ws = new WebSocket(u);\n'
            'ws.send(JSON.stringify({op: "subscribe", '
            'resourceId: "/types/com.x.Ticket/insert"}))')
    out.append(("subscribing to type CRUD instead is not flagged",
                "topic-subscription" not in [f.rule for f in check_page(crud)]))

    # A topic path that is not a subscription must stay quiet.
    mention = 'const HELP = "/topics/help-index"'
    out.append(("a topic path that is not a subscription is not flagged",
                "topic-subscription" not in [f.rule for f in check_page(mention)]))

    # Every other console rule, both ways. Until this block six of the eight
    # had no case at all, while the README said every rule was driven both ways.
    def rules(page, house=False):
        return set(f.rule for f in check_page(page, house_style=house))

    # Assembled at run time: a token-shaped literal in this file would be a
    # finding of the repository scan, rightly.
    url_safe = "Zq9-" + "x" * 39 + "="
    standard = "Zq9+" + "x" * 38 + "/="
    cases = [
        ("hardcoded-endpoint", True, "an absolute Vantiq host assigned in the page (DF-03)",
         'window.CFG = {baseUrl: "https://dev.vantiq.com/api/v1"}'),
        ("hardcoded-endpoint", False, "an editable server field's default is not",
         '<input id="server" value="https://dev.vantiq.com">'),
        ("source-token", True, "a URL-safe token in the page source",
         'const t = "%s"' % url_safe),
        ("source-token", True, "a standard-alphabet token in the page source (it was missed)",
         'const t = "%s"' % standard),
        ("source-token", False, "a base64 data URI is not a token",
         '<img src="data:image/png;base64,%s==">' % ("QUJD" * 40)),
        ("swallowed-refusal", True, "a fetch whose failure is never inspected (DF-09)",
         "const r = await fetch(u);\nrender(await r.json());"),
        ("swallowed-refusal", False, "a fetch that checks r.ok is not",
         "const r = await fetch(u);\nif (!r.ok) { showError(r) }"),
        ("grid-min-width", True, "a grid with no minmax(0, ...) guard (DF-19)",
         "#app{display:grid}"),
        ("grid-min-width", False, "a grid whose column is pinned is not",
         "#app{display:grid;grid-template-columns:minmax(0,1fr)}"),
        ("external-reference", True, "a relative asset reference in a hosted page",
         '<link rel="stylesheet" href="./styles.css">'),
        ("external-reference", False, "an in-page anchor and an absolute URL are not",
         '<a href="#top">top</a><link rel="stylesheet" href="https://cdn.example/x.css">'),
    ]
    for rule, fires, label, page in cases:
        out.append(("%s %s" % (label, "is flagged" if fires else ""), (rule in rules(page)) == fires))
    dash = u"<p>one — two</p>"
    out.append(("an em-dash is house style, silent by default", "em-dash" not in rules(dash)))
    out.append(("and reported only when house style is asked for",
                "em-dash" in rules(dash, house=True)))
    return out
