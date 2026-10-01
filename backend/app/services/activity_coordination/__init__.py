"""Activity coordination (Phase 18).

The planning board behind the coordination meeting: which Changes are planned
inside a window of dates, and - for one of them at a time - everything the
source record says.

Four modules, four different authorities:

``schedule``
    The board. Read from the local Change mirror, because it is the synchronised
    authority for planned schedule and because switching a view must not fan out
    into live ServiceNow calls.
``detail``
    One record. The summary still comes from the mirror; the rest of the form is
    read live from ServiceNow, laid out the way the instance's own form lays it
    out, because the mirror holds thirteen fields and the form holds many more.
``related``
    The six related tables the coordination modal shows. Read live, and only
    through a relationship the instance's own metadata establishes - never a
    parent column guessed from a screenshot.
``approvals``
    What the meeting approved. CloudVision's own record, in its own table: the
    one thing here that is written, and never to ServiceNow.

Everything toward ServiceNow goes through the read-only client, whose transport
refuses any verb but GET.
"""
