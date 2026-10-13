"""Measuring the assistant: a dataset, a runner, checks and a report.

This package exists so that "the answers got better" is a statement with a
denominator. It drives the production :class:`AssistantService` unchanged, records how
each turn was produced, scores independent properties of the result (route, plan,
sources, claims, numbers from SQL, citations, language, safety) and aggregates them
per category.

It never writes to ServiceNow or to the mirrors, and it blocks any outbound request to
ServiceNow made during a question. The only writes it causes are the conversation rows
the assistant itself writes for every turn.
"""
