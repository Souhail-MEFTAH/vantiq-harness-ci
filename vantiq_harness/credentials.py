# Copyright 2026 Vantiq, Inc.
# SPDX-License-Identifier: Apache-2.0
"""What a Vantiq credential looks like, defined once.

The shape, not a keyword near it, is what to match. SC-43: the first redaction
rule anchored on a nearby `token` or `credentials` key, and a minified console
assigned its credential to a variable called `ba`; no keyword, no match, and a
working credential written to disk.

This pattern used to be written out separately in the console linter and in the
contributor scrubber. The scrubber's copy was found to miss standard-alphabet
tokens and was fixed; the console linter's copy kept the same gap until both
were made to import this one.
"""
import re

# A Vantiq access token: 44 characters of base64, in either alphabet (`+` and
# `/`, or `-` and `_`), ending in `=`. Bounded on both sides so a 44-character
# slice of a longer base64 run, such as a data URI, does not match.
TOKEN_SHAPE = re.compile(r"(?<![A-Za-z0-9_\-+/])[A-Za-z0-9_\-+/]{43}=(?![A-Za-z0-9_\-+/=])")
