"""Incremental search index and retrieval foundation.

Layers, bottom up:

* ``documents`` - the searchable document value object and its hash
* ``builders`` - one deterministic builder per source
* ``sources`` - what is eligible, and the frozen boundary of a rebuild
* ``embedding`` - the deterministic test backend and the response contract
* ``freshness`` - whether a record owes work, and which work
* ``repository`` - generations, documents, chunks
* ``indexing`` - embed outside the transaction, publish inside one
* ``generations`` - build, prove, activate, roll back
* ``reconciliation`` - forward and reverse
* ``service`` - incremental refresh against the active generation
* ``retrieval`` - top-k inside the active generation
* ``status`` - safe counters

Nothing here runs at import time, and no module in this package calls an
embedding backend as a side effect of being loaded.
"""
