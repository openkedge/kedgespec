# ADR 0005 — Keep declaration, compilation, deployment and observation separate

**Status:** Accepted for Milestone 3

Keep deployment context in a workspace document, alongside the authoritative normative source and provider configuration. Preserve v0.1 and v0.2 NIR and compilations. Use versioned v0.3 records for workspace, state, plans and lifecycle judgments. Store the verified deployment and the latest fresh observation separately in SQLite. Journal provider lifecycle events and approvals in the same backend.

Use SQLite transactions, conditional state replacement and a POSIX writer lock. SQLite provides local durability and transactional isolation. The lock spans preparation and filesystem activation and serializes cooperating workspace commands while the journal can commit intermediate state. Observe actual files and consumer load status to detect drift independently of the database's last verified record.

Distinguish changed bytes, unexpected source identity, absent artifacts, profile mismatches and unresolved load state. A structural normative comparison requires independently readable source structure. Runtime evidence and feasibility changes are separate from configuration drift.
