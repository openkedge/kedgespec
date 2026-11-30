# 9. Co-locate occupancy and duties with the reference effect

Status: accepted.

Use one SQLite transaction for protected restart, capacity consumption, receipt and duty creation. Hold and validate the workspace's current authority and use serialized target transactions for accounting. Bind holds to the existing prepared operation, resource, actor, enforcement and epochs. Use explicit per-principal ceilings within the shared parent, and reject governance transitions that cannot cover retained liabilities. Historical duties remain bound to the initiating receipt and rule.

This supports one exclusive writer and a restricted target-recovery verifier. A separately coordinated effect would need a durable protocol for uncertain dispatch, retained liability and authenticated reconciliation. The existing external SQL leaf has separate semantics.
