"""Deep, resumable, read-only comparison of two CloudVision databases (brief #2, section 33).

It reads two databases (or two schemas) and writes only report files: a manifest, sealed findings
files and a readable report. It never writes to either side, never sends a request to
ServiceNow, and
never copies a value from one side into the other.
"""
