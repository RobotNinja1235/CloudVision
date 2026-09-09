# Redis

Redis is an in-memory data store used as a cache, a session store, a rate
limiter and a lightweight queue. Everything it holds lives in memory, which is
where its speed comes from and what shapes every trade-off around it.

## Data structures

Beyond strings it offers hashes, lists, sets, sorted sets and streams. The
sorted set is what makes leaderboards and time-ordered windows cheap; streams
give an append-only log with consumer groups.

## Persistence

Two mechanisms, and they answer different questions. RDB writes periodic
point-in-time snapshots - compact, fast to restore, and it loses whatever
happened since the last one. AOF appends every write command and replays it on
start - larger and slower to load, and it loses much less. They can be used
together.

## Eviction

When memory fills, the eviction policy decides what goes. `allkeys-lru` evicts
the least recently used key; `noeviction` refuses new writes instead. A cache
usually wants the first and a session store usually wants the second, because
silently evicting a session logs somebody out.

## Single-threaded execution

Command execution is effectively single-threaded, so one slow command blocks
everything behind it. `KEYS` over a large keyspace is the classic example;
`SCAN` exists precisely to avoid it.
