# External provider qualification plan

M10 provides the pinned PostgreSQL reservation profile, a disposable runner and per-provider observation. Cross-host qualification remains `BLOCKED_REMOTE_ENVIRONMENT`. The earlier disposable SQL run qualified a pinned profile on its historical software revision. [M10 qualification](../milestones/10-distributed-operational-qualification.md), [KedgeFlow compatibility](../kedgeflow-compatibility.md), [historical run](https://github.com/openkedge/kedgespec/actions/runs/46780877691)

| Area | Required qualification evidence |
| --- | --- |
| Source and provider | Record the exact KedgeSpec candidate and KedgeFlow pin `abfe6a403f6bad56c49637b71c64d4ef64d6b69c`. Verify wire schemas, toolchain, binary checksums and deployed generation. Requalify changes. |
| Topology and writers | Inventory agent callers, independent control, bridge, authoritative PostgreSQL writer, evidence verification, recovery, and privileged maintenance or break-glass writers. Map each writer to the exact protected boundary and record bypass assumptions. |
| Ownership and identity | Name governance approvers, service identity owners, database owners, evidence issuers, recovery operators and independent observers. Verify credential scope, issuance, revocation and local custody. |
| Credentials and administration | Use enrolled least-privilege disposable identities, pinned policy and schema credentials, and an independent observation identity. Record filesystem/socket ACLs, administrative assumptions and recovery access. |
| Deployment sequence | Validate the target before activation, approve the exact plan, verify deployment and independently observe adopted identity and projection digest. Simulate partial adoption and rollback. |
| Effects and faults | Verify allowed and denied operations against exact operation bindings and the independently queried database. Test stale identity, evidence rejection, duplicate submission, acknowledgment loss, and recovery. Verify operation-specific receipt and effect identity. |
| Recovery and acceptance | Capture sanitized logs, outstanding liabilities, reconciliation results, binary and artifact digests, writer inventory and the exact configuration. Obtain independent operational sign-off for the tested topology before a coverage claim. |

The disposable runbook can be scheduled through the [dedicated workflow](../../.github/workflows/kedgeflow-qualification.yml) for an approved fixture. Authorize and configure an external evaluation separately. The local occupancy profile assumes one protected SQLite transaction boundary. Multi-writer distributed accounting requires a separately qualified coordinator.
