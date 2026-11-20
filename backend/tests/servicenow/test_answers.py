"""What is kept of the instance's answer: all of it, its first records, or nothing.

The answer is the other half of the address - run the address by hand, compare with what the
instance said - so what is kept has to be the answer: byte for byte when it fits, and when it does
not, a shorter answer that is still valid JSON and says how much is missing.
"""

from __future__ import annotations

import json
from typing import Any

from app.services.servicenow.answers import keep_answer

EMPTY = '{"result":[]}'


def records(count: int, width: int = 60) -> list[dict[str, str]]:
    return [{"sys_id": f"{index:032x}", "short_description": "x" * width} for index in range(count)]


def body_of(items: list[dict[str, str]]) -> str:
    return json.dumps({"result": items}, ensure_ascii=False, separators=(",", ":"))


class TestWhatFits:
    def test_the_empty_answer_is_kept_as_it_came(self) -> None:
        kept = keep_answer(EMPTY, [], 1_000)

        assert kept is not None
        assert (kept.text, kept.size, kept.omitted) == (EMPTY, 13, 0)

    def test_the_text_is_not_rewritten(self) -> None:
        """Whitespace and key order are the instance's: the answer is shown as it came."""
        spaced = '{ "result" : [ {"b": 1, "a": 2} ] }'

        kept = keep_answer(spaced, [{"b": 1, "a": 2}], 1_000)

        assert kept is not None and kept.text == spaced

    def test_an_answer_of_exactly_the_limit_fits(self) -> None:
        text = body_of(records(2))

        kept = keep_answer(text, records(2), len(text.encode()))

        assert kept is not None and kept.omitted == 0 and kept.text == text

    def test_size_is_in_bytes_not_characters(self) -> None:
        text = body_of([{"name": "שלום עולם"}])
        assert len(text) < len(text.encode())  # Hebrew takes two bytes a letter

        kept = keep_answer(text, [{"name": "שלום עולם"}], len(text.encode()))

        assert kept is not None and kept.size == len(text.encode()) and kept.omitted == 0

    def test_a_text_that_fits_in_characters_but_not_in_bytes_is_shortened(self) -> None:
        items = [{"name": "שלום עולם" * 4} for _ in range(5)]
        text = body_of(items)
        limit = len(text)  # enough characters, too few bytes

        kept = keep_answer(text, items, limit)

        assert kept is not None and kept.size <= limit and kept.omitted > 0


class TestWhatDoesNot:
    def test_it_is_kept_as_its_first_records_and_still_valid_json(self) -> None:
        items = records(10)
        text = body_of(items)

        kept = keep_answer(text, items, 400)

        assert kept is not None
        assert kept.size <= 400
        shown = json.loads(kept.text)["result"]
        assert 0 < len(shown) < 10
        assert shown == items[: len(shown)]  # the first ones, in order, whole
        assert kept.omitted == 10 - len(shown)

    def test_the_size_it_says_is_the_size_it_is(self) -> None:
        items = records(10)

        kept = keep_answer(body_of(items), items, 400)

        assert kept is not None and kept.size == len(kept.text.encode("utf-8"))

    def test_a_record_that_does_not_fit_is_not_cut_in_half(self) -> None:
        items = records(1, width=500)

        kept = keep_answer(body_of(items), items, 100)

        assert kept is not None
        assert json.loads(kept.text) == {"result": []}
        assert kept.omitted == 1

    def test_the_shortened_answer_is_never_larger_than_the_limit(self) -> None:
        items = records(50, width=37)
        text = body_of(items)

        for limit in (14, 50, 99, 100, 101, 333, 1_000, len(text) - 1):
            kept = keep_answer(text, items, limit)
            assert kept is not None
            assert kept.size <= limit or json.loads(kept.text) == {"result": []}
            assert json.loads(kept.text)["result"] == items[: len(json.loads(kept.text)["result"])]

    def test_it_stops_walking_at_the_limit(self) -> None:
        """A page of two thousand records is walked only as far as what is kept."""

        class Counting(list[Any]):
            walked = 0

            def __iter__(self) -> Any:
                for item in super().__iter__():
                    Counting.walked += 1
                    yield item

        items = Counting(records(5_000))

        kept = keep_answer("x" * 1_000_000, items, 1_000)

        assert kept is not None
        assert Counting.walked < 100


class TestNothing:
    def test_a_limit_of_zero_keeps_no_answer(self) -> None:
        assert keep_answer(EMPTY, [], 0) is None

    def test_a_negative_limit_keeps_no_answer(self) -> None:
        assert keep_answer(EMPTY, [], -5) is None
