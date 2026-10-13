"""The Tickets, Requests and Problems dashboards.

Read-only queries over the ServiceNow mirror and the facts CloudVision derives
from it. Nothing in this package writes, and nothing in it calls a model or
ServiceNow: the derived rows it reads (``record_classifications``,
``incident_first_responses``, ``request_resource_demands``) are written by their
own background jobs.
"""
