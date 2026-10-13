# Example questions and answers

`examples.jsonl` is a compact, source-independent set of **behavioral examples**.
Every example has an authority, a question and an expected answer *pattern*.
Placeholders such as `{count}` are deliberately not filled from today's demo
database. These lines are not training samples for a fine-tuning job and are
not indexed as facts. Their job is to teach a maintainer what a good answer
looks like and to seed tests against the current and replacement models.

When adding a case: identify its source and time axis; write the direct first
sentence; state the missing-evidence behavior; include a negative assertion
(what must never be claimed); and mark any demo-specific fixture `demo_only`.
Keep held-out evaluation questions outside any runtime prompt to avoid
measuring memorization instead of generalization.
Use `scorecard.md` for a repeatable human review of answers from either model.
