"""Phase 11: the Hebrew operational assistant.

Layers, bottom up:

* ``plans`` - the typed decision about one question
* ``time_ranges`` - Hebrew and English time expressions, resolved deterministically
* ``identifiers`` - exact ServiceNow references, extracted before any model call

Nothing here runs at import time, and no module in this package calls a model
as a side effect of being loaded.
"""
