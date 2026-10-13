"""Model-derived facts about ServiceNow records, kept apart from the records.

Nothing here writes to a mirror table. A classification is a row in
``record_classifications`` that names the record it is about, the vocabulary value the model
chose, how sure it said it was, and which model and prompt produced it - so every number a
dashboard draws from it can be traced, and swapping the model is a re-run rather than a
migration.
"""
