"""A dependent read is not sent while its parent table gave no output (the owner, 2026-11-07).

Some reads hang on another table: the six related ``u_*`` tables and the files list on the Change
mirror, and the journal on the incident mirror. They were asked every hour whether or not the parent
said anything had changed. The owner's rule: **if the parent table's output is empty, the tables
that hang on it are not asked for at all** - no longest age, no exceptions for a busy table or a
planned activity. This decides, per dependent read and per round, whether the request leaves, and
**only ever by waiting**, never by forgetting:

* Every read here is a *window* from a stored position to the round's moment. A slot that sends no
  request leaves the position where it is, so the next read that is sent asks for the whole gap
  (the same property that lets one catch-up round cover an outage). Nothing is lost by waiting.
* A read is sent for exactly these reasons, and skipped when none applies::

      off          the rule is switched off (``DEPENDENT_QUIET_ENABLED=false``): every read is sent
      never_read   the dependent has no position yet, or no read of it is on record: the first
                   look is always sent
      retry        its last attempt failed or was cut off: a failure is tried again at the next
                   slot, from the position it kept (the runbook's rule, section 5)
      parent_moved the parent table changed since the dependent's position - the activity or the
                   incident the dependent hangs on was touched, so it may have changed too

What the owner accepted by choosing this rule: **a child row changing says nothing about its
parent.** Editing a roll-back step stamps the step's ``sys_updated_on``, not the Change's; a file
attached to an activity does not touch the activity (see :mod:`app.services.activity_children
.detect`). A quiet parent therefore holds back a change made only on a child until the parent moves
- and then the one read that is sent asks for everything since the position.

The journal is the exception where the parent is a proof: a customer-visible comment is a field of
the incident, so adding one moves the incident's own ``sys_updated_on``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: The label a skipped read carries (a blockage that is not a failure: ``PlanTableResult.waiting``).
QUIET_DEPENDENT = "quiet_dependent"

#: Why a dependent read is sent (the reasons a skip is refused).
READ_OFF = "off"
READ_NEVER = "never_read"
READ_RETRY = "retry"
READ_PARENT_MOVED = "parent_moved"

#: Why a dependent read is not sent.
SKIP_QUIET = "quiet"


@dataclass(frozen=True)
class Policy:
    """Whether a dependent read waits for its parent at all."""

    enabled: bool = True

    @property
    def active(self) -> bool:
        """Whether skipping is on."""
        return self.enabled


@dataclass(frozen=True)
class Decision:
    """Whether to send one dependent read this round, and the one word that says why."""

    skip: bool
    reason: str

    @property
    def read(self) -> bool:
        return not self.skip


def policy_from(settings: Any) -> Policy:
    """The policy the deployment's settings describe (``DEPENDENT_QUIET_ENABLED``)."""
    return Policy(enabled=bool(settings.dependent_quiet_enabled))


def decide(
    policy: Policy,
    *,
    position: object | None,
    parent_moved: bool,
    has_read: bool,
    last_failed: bool = False,
) -> Decision:
    """Send the read, or skip it. ``position`` is where the dependent was last read through.

    ``has_read`` says a read of it is on record (False: it was never asked, so its first look is
    sent); ``last_failed`` says that last attempt failed or was cut off. The order of the checks is
    the order of the reasons in the module docstring, so the reason a read was sent is the first
    that applies.
    """
    if not policy.active:
        return Decision(False, READ_OFF)
    if position is None or (not has_read and not last_failed):
        return Decision(False, READ_NEVER)
    if last_failed:
        return Decision(False, READ_RETRY)
    if parent_moved:
        return Decision(False, READ_PARENT_MOVED)
    return Decision(True, SKIP_QUIET)


__all__ = [
    "QUIET_DEPENDENT",
    "READ_NEVER",
    "READ_OFF",
    "READ_PARENT_MOVED",
    "READ_RETRY",
    "SKIP_QUIET",
    "Decision",
    "Policy",
    "decide",
    "policy_from",
]
