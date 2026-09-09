# API gateways and ingress

A gateway sits in front of services and gives clients one address. Routing,
authentication, rate limiting and TLS termination happen there instead of being
reimplemented in every service.

## Routing and TLS

Requests are matched by host, path or header and forwarded to a backend. The
gateway usually terminates TLS, which is what makes certificate lifetime an
operational concern: an expired certificate breaks every route behind it at
once, and expiry is the single most common cause of a sudden total outage.

## Cross-cutting concerns

Authentication at the edge means a service can trust that a request reaching it
was authenticated. Rate limiting protects backends from a client that is either
misbehaving or unexpectedly popular. Both belong at the edge, where they are
implemented once.

## Failure behaviour

Timeouts, retries and circuit breaking decide what a client sees when a backend
is unwell. Retries need care: retrying a request that is merely slow multiplies
the load on something already struggling, which is how a partial outage becomes
a total one.

## The trade-off

Everything routes through it, so it is a single point of failure and is run
redundantly. Its configuration is production-critical in a way that is easy to
underestimate.
