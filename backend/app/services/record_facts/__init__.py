"""The facts the Tickets, Requests and Problems dashboards draw that ServiceNow does not hold.

Three steps, each reading what it needs and writing one derived table - never a mirror, and never
ServiceNow:

``first_response``
    when each ticket was first answered, from its customer-visible journal;
``request_variables``
    what each request's catalogue form said: whether it is an urgent production issue, which
    project it is for and which resources it asks for;
``problem_nature``
    what kind of fault each problem is, chosen by the classifier model from its title and
    description.

Each step finds its own work - records with no row yet, or whose source has moved - so a quiet
cycle asks ServiceNow, and the model, for nothing. The domain job that runs them on the
scheduler is :mod:`app.jobs.domains.record_facts_job`.
"""
