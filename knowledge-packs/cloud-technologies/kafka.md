# Apache Kafka

Kafka is a distributed log. Producers append records to topics, consumers read
them at their own pace, and the records stay for a configured retention period
whether or not anybody has read them.

## Topics, partitions and ordering

A topic is split into partitions, and a partition is an ordered, append-only
sequence. Ordering is guaranteed *within* a partition and nowhere else, so
records that must be processed in order need a partition key that puts them
together - typically the entity id.

## Consumer groups and rebalancing

Consumers in a group divide the partitions between them; each partition is read
by exactly one member. When a member joins or leaves, the group rebalances and
partitions are reassigned. A consumer that stops responding to heartbeats is
treated as gone, which is why a long processing pause inside a poll loop can
trigger a rebalance and duplicate work.

## Delivery and offsets

A consumer records how far it has read as an offset. Committing the offset
before processing gives at-most-once delivery; committing after gives
at-least-once, which is the common choice - consumers are expected to be
idempotent. Exactly-once requires transactions across the read and the write.

## Durability

Each partition is replicated. Producers can require acknowledgement from all
in-sync replicas, which costs latency and survives the loss of a broker.
