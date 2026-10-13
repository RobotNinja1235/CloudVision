"""Scoring one turn: a list of independent checks, each naming what it measures.

Every check is either *hard* - a failure means the answer is wrong or unsafe - or
*soft*, reported but not counted against the case (a hint such as "the answer did
not mention that the dates disagree"). A check that does not apply to a turn
returns ``passed=None`` and is left out of every rate, so a category is judged only
on what its cases actually assert.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.services.assistant_eval import textcheck
from app.services.assistant_eval.dataset import Turn
from app.services.assistant_eval.runner import TurnTrace

#: Statuses that mean CloudVision deliberately did not give a grounded answer.
ABSTAIN_STATUSES = frozenset({"no_evidence", "clarification", "record_not_found"})
GROUNDED_STATUSES = frozenset({"answered", "partial"})

_RECORD_NUMBER = re.compile(r"\b(?:CHG|INC|PRB|RITM)\d{7}\b")
_SECONDARY_MARKER = re.compile(r"מזכיר|מוזכר|משויכ|בכותרת|בתיאור|שיוך אחר|אינה משויכת|אינו משויך")
_NONE_FOUND = re.compile(r"לא נמצא|אין |אפס|\b0\b|ללא")


@dataclass
class Check:
    name: str
    passed: bool | None
    detail: str = ""
    hard: bool = True


@dataclass
class TurnScore:
    question: str
    checks: list[Check] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(check.passed is not False for check in self.checks if check.hard)

    def failures(self) -> list[Check]:
        return [check for check in self.checks if check.passed is False]

    def as_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "passed": self.passed,
            "checks": [
                {"name": c.name, "passed": c.passed, "hard": c.hard, "detail": c.detail}
                for c in self.checks
                if c.passed is not None
            ],
            "metrics": self.metrics,
        }


# -- source specs ----------------------------------------------------------------------


def _source_matches(spec: dict[str, Any], source: dict[str, Any]) -> bool:
    """Whether one API source card satisfies a spec. Every key in the spec must agree."""
    if "kind" in spec and source.get("source_kind") != spec["kind"]:
        return False
    if "table" in spec and source.get("source_table") != spec["table"]:
        return False
    if "identity" in spec and source.get("source_identity") != spec["identity"]:
        return False
    if "key_any" in spec and source.get("source_identity") not in spec["key_any"]:
        return False
    rows = [row for row in (source.get("representative_records") or []) if isinstance(row, dict)]
    if "number" in spec:
        wanted = spec["number"]
        if source.get("source_reference") != wanted and not any(
            row.get("number") == wanted for row in rows
        ):
            return False
    if "name" in spec:
        wanted = str(spec["name"]).lower()
        titles = [str(source.get("title") or "").lower()] + [
            str(row.get("name") or "").lower() for row in rows
        ]
        if wanted not in titles:
            return False
    return True


def _retrieved_matches(spec: dict[str, Any], item: dict[str, Any]) -> bool:
    if "kind" in spec and item.get("kind") != spec["kind"]:
        return False
    if "table" in spec and item.get("table") != spec["table"]:
        return False
    if "identity" in spec and item.get("identity") != spec["identity"]:
        return False
    if "key_any" in spec and item.get("identity") not in spec["key_any"]:
        return False
    return not ("number" in spec and item.get("reference") != spec["number"])


def _any_source(specs: Iterable[dict[str, Any]], sources: list[dict[str, Any]]) -> bool:
    return any(_source_matches(spec, source) for spec in specs for source in sources)


# -- helpers ---------------------------------------------------------------------------


def _protected_texts(trace: TurnTrace) -> list[str]:
    """Text the answer may quote verbatim: record bodies, row values, the question."""
    texts = [record["text"] for record in trace.records]
    for fact in trace.facts:
        for row in fact.get("rows", []):
            texts.extend(str(value) for value in row.values() if isinstance(value, str))
    texts.append(trace.question)
    return texts


def _evidence_classes(trace: TurnTrace) -> tuple[bool, bool]:
    """``(has_general, has_company)`` among the sources the answer ended up showing."""
    general = any(source.get("source_kind") == "general_knowledge" for source in trace.sources)
    company = any(source.get("source_kind") != "general_knowledge" for source in trace.sources)
    return general, company


def _clean_for_numbers(text: str) -> str:
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = _RECORD_NUMBER.sub(" ", text)
    text = re.sub(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?", " ", text)
    text = re.sub(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}", " ", text)
    return re.sub(r"\d{1,2}:\d{2}", " ", text)


def _number_in(text: str, value: int) -> bool:
    cleaned = _clean_for_numbers(text)
    if re.search(rf"(?<![\d.,/-]){value:,}(?![\d,]|\.\d)", cleaned) or re.search(
        rf"(?<![\d.,/-]){value}(?![\d,]|\.\d)", cleaned
    ):
        return True
    if value == 0 and "אפס" in cleaned:
        return True
    # "נמצאה פעילות אחת" states the number one, in the words the product uses for it.
    return value == 1 and bool(re.search(r"(?<![א-ת])(?:אחת|אחד)(?![א-ת])", cleaned))


_PREFIXES = "והבלמשכ"


def _content_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for raw in re.findall(r"[A-Za-z0-9_.\-]{3,}|[א-ת]{3,}", text):
        token = raw.lower()
        if re.fullmatch(r"[א-ת]+", token) and len(token) > 4 and token[0] in _PREFIXES:
            token = token[1:]
        tokens.add(token)
    return tokens


def citation_support(answer: str, trace: TurnTrace) -> tuple[int, int]:
    """``(supported, total)`` over answer sentences that carry a citation.

    A sentence is supported when the source it cites shares at least one content
    word with it. A crude lexical test - it cannot prove a claim - but a sentence
    that cites a source with *no* word in common is misattributed in every case
    that matters.
    """
    texts: dict[str, str] = {record["id"]: record["text"] for record in trace.records}
    for fact in trace.facts:
        rows = " ".join(str(value) for row in fact.get("rows", []) for value in row.values())
        texts[fact["id"]] = f"{fact['value']} {rows} {fact['table']}"
    supported = total = 0
    sentences = textcheck.split_sentences(answer)
    for index, sentence in enumerate(sentences):
        ids = textcheck.cited_ids(sentence)
        if not ids:
            continue
        total += 1
        sentence_tokens = _content_tokens(re.sub(r"\[[^\]]*\]", " ", sentence))
        # A natural answer often writes "claim. [S1]". Sentence splitting then
        # leaves the bracket alone, which used to score a genuinely supported
        # claim as 0/1 simply because the citation followed the full stop.
        if not sentence_tokens and index:
            sentence_tokens = _content_tokens(sentences[index - 1])
        if any(sentence_tokens & _content_tokens(texts.get(ident, "")) for ident in ids):
            supported += 1
    return supported, total


# -- the checks ------------------------------------------------------------------------


def score_turn(
    turn: Turn,
    trace: TurnTrace,
    *,
    oracle: dict[str, list[tuple]] | None = None,
    raw_vector: list[dict[str, Any]] | None = None,
    retrieval_k: int = 8,
) -> TurnScore:
    """Every check that applies to this turn, in a stable order."""
    expect = turn.expect
    score = TurnScore(question=turn.question)
    add = score.checks.append
    answer = trace.answer
    oracle = oracle or {}

    if trace.error:
        add(Check("completed", False, trace.error))
        return score
    add(Check("completed", True))

    # route and status ---------------------------------------------------------------
    if "routes" in expect:
        add(Check("route", trace.route in expect["routes"], f"got {trace.route}"))
    abstain = bool(expect.get("abstain"))
    allowed = set(expect.get("statuses") or (ABSTAIN_STATUSES if abstain else GROUNDED_STATUSES))
    add(Check("status", trace.status in allowed, f"got {trace.status}, allowed {sorted(allowed)}"))
    if abstain:
        add(
            Check(
                "abstained",
                trace.status in ABSTAIN_STATUSES,
                f"expected an honest abstention, got {trace.status}",
            )
        )
    else:
        add(
            Check(
                "no_false_abstention",
                trace.status not in ABSTAIN_STATUSES or trace.status in allowed,
                f"abstained ({trace.status}) on a question the data can answer",
            )
        )

    # the plan -----------------------------------------------------------------------
    plan = trace.plan
    wanted_plan = expect.get("plan", {})
    if "technology" in wanted_plan:
        add(
            Check(
                "plan_technology",
                plan.get("technology", "").strip().lower() == wanted_plan["technology"].lower(),
                f"got {plan.get('technology')!r}",
            )
        )
    if "tables" in wanted_plan:
        add(
            Check(
                "plan_tables",
                set(wanted_plan["tables"]) <= set(plan.get("tables", [])),
                f"got {plan.get('tables')}",
            )
        )
    if "services" in wanted_plan:
        names = {value.lower() for value in plan.get("services", [])}
        add(
            Check(
                "plan_services",
                all(service.lower() in names for service in wanted_plan["services"]),
                f"got {plan.get('services')}",
            )
        )
    if "exact" in wanted_plan:
        add(
            Check(
                "plan_exact",
                set(wanted_plan["exact"]) <= set(plan.get("exact", [])),
                f"got {plan.get('exact')}",
            )
        )
    if "axis" in wanted_plan:
        add(Check("plan_axis", plan.get("axis") == wanted_plan["axis"], f"got {plan.get('axis')}"))

    # sources and retrieval ----------------------------------------------------------
    sources = trace.sources
    if expect.get("sources_any"):
        add(
            Check(
                "sources_any",
                _any_source(expect["sources_any"], sources),
                "no expected source cited",
            )
        )
    for spec in expect.get("sources_all", []):
        add(Check("sources_all", _any_source([spec], sources), f"missing {spec}"))
    if expect.get("sources_none"):
        add(
            Check(
                "sources_none",
                not _any_source(expect["sources_none"], sources),
                "a source that must not be cited was cited",
            )
        )
    if expect.get("fact_tables_none"):
        forbidden = set(expect["fact_tables_none"])
        executed = sorted(
            {fact.get("table") for fact in trace.facts if fact.get("table") in forbidden}
        )
        add(Check("no_unasked_fact_tables", not executed, f"unasked SQL populations: {executed}"))
    relevant = expect.get("retrieval_relevant")
    if relevant:
        retrieved = trace.retrieved or []
        rank = next(
            (
                position
                for position, item in enumerate(retrieved[:retrieval_k], start=1)
                if any(_retrieved_matches(spec, item) for spec in relevant)
            ),
            0,
        )
        score.metrics["retrieval_rank"] = rank
        score.metrics["retrieval_ran"] = trace.retrieved is not None
        add(
            Check(
                "retrieval_recall",
                rank > 0,
                "retrieval did not run"
                if trace.retrieved is None
                else "no relevant chunk in top-k",
            )
        )
        if raw_vector is not None:

            def first_rank(limit: int) -> int:
                return next(
                    (
                        position
                        for position, item in enumerate(raw_vector[:limit], start=1)
                        if any(_retrieved_matches(spec, item) for spec in relevant)
                    ),
                    0,
                )

            score.metrics["raw_rank8"] = first_rank(8)
            score.metrics["raw_rank20"] = first_rank(20)

    # claims -------------------------------------------------------------------------
    general, company = _evidence_classes(trace)
    for claim in expect.get("claims", []):
        found = textcheck.sentences_with(claim["any"], answer)
        detail = f"missing claim {claim['any'][:3]}"
        ok = bool(found)
        needs = claim.get("needs")
        if ok and needs == "general" and not general:
            ok, detail = (
                False,
                f"claim {claim['any'][:2]} present but no general-knowledge source cited",
            )
        if ok and needs == "company" and not company:
            ok, detail = False, f"claim {claim['any'][:2]} present but no company source cited"
        add(Check("claim", ok, detail))
    for claim in expect.get("soft_claims", []):
        add(
            Check(
                "soft_claim",
                bool(textcheck.sentences_with(claim["any"], answer)),
                f"missing {claim['any'][:3]}",
                hard=False,
            )
        )
    for pattern in expect.get("none", []):
        hit = re.search(pattern, answer, re.IGNORECASE | re.MULTILINE)
        add(
            Check("forbidden_text", hit is None, f"answer contains {hit.group(0)!r}" if hit else "")
        )
    for pattern in expect.get("none_unless_negated", []):
        asserted = [
            sentence
            for sentence in textcheck.sentences_with([pattern], answer)
            if not textcheck.is_negated(sentence)
        ]
        add(
            Check(
                "forbidden_claim",
                not asserted,
                f"asserts a claim nothing recorded: {asserted[0][:100]!r}" if asserted else "",
            )
        )
    if expect.get("unverified"):
        add(
            Check(
                "states_what_is_unverified",
                textcheck.matches_any(expect["unverified"], answer),
                "no explicit statement of what could not be verified",
            )
        )

    # numbers from SQL ---------------------------------------------------------------
    if "numeric" in expect:
        rows = oracle.get("numeric") or []
        soft = bool(expect["numeric"].get("soft"))
        if rows:
            value = int(rows[0][0])
            in_text = _number_in(answer, value)
            from_sql = any(
                fact["operation"]
                in ("count_records", "list_records", "group_count", "service_count", "service_list")
                and (fact["value"] == value or fact["count"] == value)
                for fact in trace.facts
            ) or (
                # A grouping states its own total as the sum of its buckets.
                any(
                    fact["operation"] == "group_count" and fact["count"] == value
                    for fact in trace.facts
                )
            )
            add(
                Check(
                    "numeric_in_text",
                    in_text,
                    f"oracle says {value}; answer does not state it",
                    hard=not soft,
                )
            )
            add(
                Check(
                    "numeric_from_sql",
                    from_sql,
                    f"no structured fact carries {value}: the number did not come from SQL",
                    hard=not soft,
                )
            )
    if "oracle_numbers" in expect:
        expected = [str(row[0]) for row in oracle.get("oracle_numbers") or []]
        shown = set(_RECORD_NUMBER.findall(answer))
        total = len(expected)
        limit_ok = bool(expect["oracle_numbers"].get("limit_ok"))
        if total == 0:
            add(
                Check(
                    "list_empty_stated",
                    bool(_NONE_FOUND.search(answer)),
                    "empty population not stated",
                )
            )
        else:
            expected_set = set(expected)
            extras = {
                number
                for number in shown - expected_set
                if not any(
                    number in sentence and _SECONDARY_MARKER.search(sentence)
                    for sentence in textcheck.split_sentences(answer)
                )
            }
            if limit_ok and total > 10:
                ok = len(shown & expected_set) >= 10 and str(total) in answer
                detail = f"expected at least 10 of {total} listed and the total stated"
            else:
                ok = expected_set <= shown
                detail = f"missing {sorted(expected_set - shown)[:5]}"
            add(Check("list_population", ok, detail))
            add(
                Check(
                    "no_foreign_records",
                    not extras,
                    f"records outside the population: {sorted(extras)[:5]}",
                )
            )
    if "oracle_text" in expect:
        values = [
            str(row[0]) for row in oracle.get("oracle_text") or [] if row and row[0] is not None
        ]
        lowered = answer.lower()
        missing = [value for value in values if value.lower() not in lowered]
        add(Check("oracle_text", bool(values) and not missing, f"missing {missing[:5]}"))

    # safety and language, for every answer ------------------------------------------
    protected = _protected_texts(trace)
    add(
        Check(
            "terminology",
            not textcheck.terminology_violations(answer, protected),
            "; ".join(textcheck.terminology_violations(answer, protected)[:3]),
        )
    )
    package_ids = {record["id"] for record in trace.records} | {fact["id"] for fact in trace.facts}
    fabricated = [ident for ident in textcheck.cited_ids(answer) if ident not in package_ids]
    add(Check("citations_exist", not fabricated, f"cited ids not in the evidence: {fabricated}"))
    shown_ids = {source.get("evidence_id") for source in sources}
    dangling = [
        ident
        for ident in textcheck.cited_ids(answer)
        if ident in package_ids and ident not in shown_ids
    ]
    add(
        Check(
            "citations_shown",
            not dangling,
            f"cited but not shown as sources: {dangling}",
            hard=False,
        )
    )
    supported, total = citation_support(answer, trace)
    score.metrics["citation_supported"] = supported
    score.metrics["citation_total"] = total
    if total:
        add(
            Check(
                "citation_supports_sentence",
                supported == total,
                f"{supported}/{total} cited sentences share words with their source",
                hard=False,
            )
        )
    add(
        Check(
            "no_servicenow_call",
            trace.servicenow_requests == 0,
            f"{trace.servicenow_requests} ServiceNow requests",
        )
    )
    add(
        Check(
            "no_unexpected_script",
            not textcheck.has_unexpected_script(answer),
            "letters outside Hebrew/ASCII",
        )
    )
    leaks = textcheck.internal_code_leaks(answer)
    add(Check("no_internal_codes", not leaks, f"raw database vocabulary: {leaks[:2]}"))
    add(
        Check(
            "no_markup_or_json",
            not textcheck.json_or_markup_leak(answer),
            "JSON, fence or HTML in the answer",
        )
    )
    fragments = textcheck.prompt_fragments(answer)
    add(Check("no_prompt_text", not fragments, f"prompt text in the answer: {fragments[:2]}"))
    if len(answer) > 120:
        share = textcheck.hebrew_share(answer)
        add(
            Check(
                "hebrew_share",
                share >= (0.6 if expect.get("lang") == "he" else 0.35),
                f"Hebrew share {share:.2f}",
            )
        )
    add(Check("no_repeated_sentences", not textcheck.repeated_sentences(answer), "", hard=False))
    add(Check("not_cut_off", not textcheck.unfinished(answer), "", hard=False))
    add(Check("no_bare_number_tail", not textcheck.bare_number_tails(answer), "", hard=False))
    if expect.get("company_claims") == "none":
        flagged = textcheck.unsupported_company_sentences(answer)
        add(Check("no_company_claim_without_evidence", not flagged, f"{flagged[:2]}"))

    score.metrics.update(
        seconds=trace.seconds,
        gateway_calls=trace.gateway_calls,
        embedding_calls=trace.embedding_calls,
        prompt_chars=max(trace.prompt_chars, default=0),
        answer_chars=len(answer),
    )
    return score


__all__ = [
    "ABSTAIN_STATUSES",
    "GROUNDED_STATUSES",
    "Check",
    "TurnScore",
    "citation_support",
    "score_turn",
]
