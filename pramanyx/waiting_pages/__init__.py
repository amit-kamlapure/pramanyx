"""What each of the platform's pages holds that waits on a person, read into the one "Needs you" list (audit R9,
2026-12-09; `record/needs_you_pages.py` is the frame, `record/needs_you.py` the list). One reader per page's former box,
by the page's own rule: `work.py` the pages of work (Evals, Evidence, the Decision log, Agent runs, the AI Factory,
Actions, Monitors, the Semantic Layer, the Ontology, Memory), `install.py` the install's own (Security & Audit, the
Scorecard, Spend, Access, Models, Integrations, Delivery, the Catalog, Documents, owners). Outside the kernel on purpose:
they read each page's stores and words, which the kernel does not hold.
"""
