# PostgreSQL

PostgreSQL is a relational database that stores data in tables and answers
questions about it in SQL. It is the usual choice when the data has a shape
worth enforcing and the answers have to be exactly right.

## What it guarantees

Transactions are ACID. A transaction either happens completely or not at all,
concurrent transactions do not see each other's half-finished work, and once a
commit returns the data survives the machine losing power. That last guarantee
comes from the write-ahead log: changes are written to the log and flushed
before they are applied to the data files, so a crash is recovered by replaying
the log.

## Replication and reading

A primary accepts writes and streams its write-ahead log to replicas. Replicas
can serve reads, which is how read-heavy workloads scale. Replication is
asynchronous by default, so a replica can lag behind the primary by a short
interval - a read from a replica may not see a write that has just committed.
Synchronous replication removes the lag at the cost of write latency.

## What tends to go wrong

Long-running transactions hold back cleanup: PostgreSQL keeps old row versions
until no transaction can still see them, so an idle transaction left open can
grow a table indefinitely. Connection counts are another common limit - each
connection is a process, so a pooler usually sits in front. Slow queries are
most often a missing index or a query the planner cannot use one for.

## Backups

A physical base backup plus the archived write-ahead log allows recovery to any
point in time. A backup nobody has restored is a hypothesis rather than a
backup, which is why restore drills matter more than backup schedules.
