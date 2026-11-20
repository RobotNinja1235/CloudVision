"""What the instance answered to a request, as much of it as is kept.

The "ServiceNow queries" window can show the output of a table's last request: the very JSON the
instance sent, which is the other half of "run this address by hand and see whether it answers
``{"result": []}``". It is kept the way the address is - one answer per table, replaced by the next
request - and bounded the same way it is on the wire: by a number of bytes, ``SERVICENOW_LAST_
ANSWER_BYTES``, so what a table can hold is known whatever the instance sends.

* An answer that fits is kept **as it came**, byte for byte: the empty one, the six rows, the page.
* An answer that does not fit is kept as **its first records**, written back as valid JSON
  (``{"result":[...]}``), with a count of the records that are not in it. Cut in the middle of a
  record it would be text nobody can read; cut between records it is an answer that is simply
  shorter.
* ``0`` keeps nothing: the address and the count of the rows are still kept, the answer is not.

The cost is proportional to what is kept, not to what was sent: a page of two thousand records is
walked only as far as the limit.
"""

from __future__ import annotations

import json
from typing import Any

from app.services.servicenow.dispatch import KeptAnswer

#: What an answer with no record is, and the pieces a shortened one is put together from.
_OPEN = '{"result":['
_CLOSE = "]}"


def keep_answer(text: str, records: list[Any], limit_bytes: int) -> KeptAnswer | None:
    """The part of this answer that is kept: all of it, its first records, or nothing."""
    if limit_bytes <= 0:
        return None
    # A text longer than the limit in characters is longer in bytes: no need to encode it to know.
    if len(text) <= limit_bytes:
        size = len(text.encode("utf-8"))
        if size <= limit_bytes:
            return KeptAnswer(text=text, size=size, omitted=0)

    used = len(_OPEN) + len(_CLOSE)
    pieces: list[str] = []
    for record in records:
        piece = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        cost = len(piece.encode("utf-8")) + (1 if pieces else 0)
        if used + cost > limit_bytes:
            break
        pieces.append(piece)
        used += cost
    shortened = _OPEN + ",".join(pieces) + _CLOSE
    return KeptAnswer(
        text=shortened, size=len(shortened.encode("utf-8")), omitted=len(records) - len(pieces)
    )


__all__ = ["keep_answer"]
