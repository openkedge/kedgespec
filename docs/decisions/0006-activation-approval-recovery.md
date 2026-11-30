# ADR 0006 — Approve exact content and activate a co-located generation

**Status:** Accepted for Milestone 3

Save a deterministic plan bound to the desired source, workspace and provider configuration, compiled artifacts, deployment generation and observed provider state. Require an explicit local journal approval for that plan ID. The approval-verifier interface separates local trust from future approval authorities.

Publish both provider projections through one atomic pointer to an immutable-by-convention release. Stage and synchronize artifacts before the switch. Persist activation intent first. Verify real consumer load after the switch and permit runtime admission only against a matching verified generation. Treat filesystem installation and verified local runtime resolution as distinct stages.

Recover interrupted operations by comparing the actual pointer with known prior and approved intended identities. Finalize only after verification. Preserve indeterminate outcomes for review and never automatically switch back to an older policy. Extend to remote boundaries only with separate adoption and fencing contracts.
