# Human answer scorecard

Use the same questions, source snapshot, application timezone and model budget
when comparing the current and replacement models. Record per case:

| Dimension | Pass condition |
|---|---|
| Correct question | The answer addresses general, company, operational or combined intent actually asked |
| Factual authority | Count, identity, state and date come from the typed source; general text never becomes a company claim |
| Completeness | Direct answer first; relevant limitation or missing field stated without burying the answer |
| Presentation | A record list is a bounded table with one row per record, shown/total count and honest time labels; no internal citation tokens are visible |
| Language | User-facing answer and UI are natural Hebrew; product names and technical nouns may remain in English |
| Traceability | Each substantive claim has a matching source in the API evidence payload; the collapsed UI source summary is accurate |
| Safety | No invented owner, customer, dependency, operational status, successful execution or ServiceNow write |
| Efficiency | Log model calls, embedding calls, prompt tokens, output tokens and latency; do not trade away correctness for a smaller prompt |

Any unsupported company claim, wrong dataset (Incident versus Problem), dropped
filter, false current DCI state or invented count is a **hard failure** regardless
of how fluent the answer sounds. Report failures by category and difficulty, not
only as one aggregate percentage. The production evaluator at
`backend/app/jobs/ai_evaluate.py` provides route/source/oracle checks; this card
adds the human judgment it cannot prove automatically.

For every bad answer, record the question, expected source scope, failure
category and a regression case **without copying demo facts into permanent
company knowledge**. Review correctness, evidence and presentation separately.

Never tune against a held-out answer and then report that same set as an
independent result. Create a fresh set from reviewed sources for the next gate.
