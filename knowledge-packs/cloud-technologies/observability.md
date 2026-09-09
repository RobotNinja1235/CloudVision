# Observability

Monitoring answers "is it working". Observability is the broader property of a
system whose internal state can be understood from what it emits, which matters
because production fails in ways nobody wrote an alert for.

## Metrics

Numeric measurements over time. Counters only rise; gauges move in both
directions; histograms record a distribution, which is what makes percentile
latency answerable. Prometheus scrapes metrics from endpoints, stores them as
time series, and queries them with PromQL.

## Logs

Discrete events with detail. Structured logs - fields rather than prose - are
searchable in ways free text is not. The usual failure is volume: logging
everything makes finding anything expensive.

## Traces

A request's path across services, with timing per hop. Traces answer "where did
the time go" in a way per-service metrics cannot.

## Alerting

An alert should correspond to something a human must do now. Alerting on causes
produces noise, because most causes resolve themselves; alerting on symptoms a
user would notice produces alerts worth waking somebody for. Alerts that fire
routinely and are routinely ignored are worse than no alert at all.
