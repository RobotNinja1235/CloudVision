"""Editing the company's own knowledge, and reading everything it rests on.

Split by what may be written rather than by table.

``customers``, ``systems``  CloudVision-owned, fully editable.
``catalog``                 the ServiceNow catalogue - read only - plus the
                            dependency edges and knowledge profiles CloudVision
                            attaches to it.
``indexing``                making a committed edit searchable, afterwards.
"""
