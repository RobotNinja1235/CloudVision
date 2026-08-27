"""Deterministic dashboard aggregation.

Analytics here are SQL over authoritative PostgreSQL columns. No model call,
no retrieval, no embedding: a number a model summarised out of retrieved text
is a worse number than one the database computed, and these are exactly the
questions the database answers well.
"""
