"""Synchronisation support: run audit, watermark handoff, cursors, locking.

Deliberately empty of imports.

This package used to re-export fifteen names from `audit` and `watermark` at
package level. Nothing imported any of them - every caller in the project
imports a submodule (`from app.services.sync import audit`, `watermark`,
`knowledge_sources`, `servicenow_sync`) - so the re-exports bought nothing and
cost the one thing a package init can cost: importing *any* submodule executed
them.

That is what turned one bad edge into four broken modules. `app.services.sync.
locking` is a few lines of advisory-lock arithmetic with no dependencies of its
own, but importing it ran this file, which ran `watermark`, which since Phase
15.7 runs `cursor`; and `source_publication` - a low-level barrier that the
ServiceNow importer itself imports - imports `locking`. A cycle anywhere under
`app.services.sync` therefore reached every module that touches the barrier.

Keeping this file empty means importing a submodule imports that submodule.
"""
