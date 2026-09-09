# OpenShift and Kubernetes

OpenShift is a Kubernetes distribution with an opinionated set of additions:
integrated builds, image streams, routes, and stricter defaults for security.
Kubernetes itself schedules containers across a cluster and keeps the running
state matching a declared state.

## The declarative model

Objects describe what should exist - a Deployment says how many replicas of an
image to run - and controllers work continuously to make reality match. There
is no "apply once" step; removing a pod by hand simply causes it to be
recreated.

## Scheduling and health

The scheduler places pods on nodes with room, respecting requests, limits,
affinities and taints. Liveness probes restart a container that has stopped
working; readiness probes take it out of the load-balancing rotation without
restarting it. Confusing the two produces either restart loops or traffic sent
to something not ready for it.

## Networking

Every pod gets an address. A Service gives a stable name and load-balances
across the pods behind it. Ingress, or an OpenShift Route, exposes a service
outside the cluster.

## Security defaults

OpenShift refuses by default a great deal Kubernetes permits - notably running
containers as root - through security context constraints. Images that assume
root often need adjusting rather than the constraint being relaxed.
