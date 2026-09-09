# Object storage

Object storage keeps whole objects - a file plus its metadata - addressed by a
key inside a bucket, reached over HTTP. It is not a filesystem: there are no
directories, no partial in-place writes, and "renaming" means copying.

## What it is good at

Capacity and durability. Objects are replicated or erasure-coded across
failure domains, so the durability figures are very high and capacity is
effectively a billing question rather than a provisioning one. It suits
backups, media, logs, data-lake files and anything written once and read many
times.

## Consistency

Modern object stores offer read-after-write consistency for new objects: a
successful write is immediately readable. Listings can still lag, so a workflow
that writes an object and then finds it by listing the bucket is more fragile
than one that addresses it by key.

## Access

Credentials are usually scoped by policy per bucket or prefix. Pre-signed URLs
grant time-limited access to a single object without sharing credentials.

## Costs that surprise people

Storage is cheap and requests are not. A workload that lists a large bucket
repeatedly, or reads millions of tiny objects, is usually paying far more for
requests than for capacity.
