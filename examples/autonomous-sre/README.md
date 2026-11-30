# Autonomous SRE demo

From the repository root after installing KedgeSpec, run `python examples/autonomous-sre/demo.py` to evaluate all ten scenarios. `restart.yaml` is also a standalone case for `kedgespec evaluate`. The scenarios use fixture timestamps and simulated observations.

The budget observation is the projected concurrent disruption count including the proposed action, supplied by the caller for its snapshot. The pairwise demonstration reuses a snapshot whose projection is five for each alternative. The known count supports only a local check. The execution requirements separately tell the caller to reserve from an authoritative pool. During this fixture's incident the recovery tenet favors failover as the quicker path, while the local-remediation tenet can simultaneously favor restart. The evaluator records the conflict.

The example's committed restart at 16:00 UTC creates a health-verification duty due at 16:05 UTC. A trace cut at 16:01 has a pending duty until a timestamped fulfillment names the trigger, principal, and outcome. Scenario 9 removes the tenets and changes the governance revision while reusing the same mandatory rules and evidence.
