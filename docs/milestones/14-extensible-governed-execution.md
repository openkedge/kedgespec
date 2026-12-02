# M14 | Extensible governed execution

Reviewed baseline `6bcdd8abc34184ad6a851029fac5cd65286a23e9` used
KedgeSpec `0.8.0a5` and `acac-spec/0.8-draft`. Baseline local checks
passed 186 product tests, five portable runner tests, and current
portable profiles (38 native and 48 independent Node vector passes).
Legacy native CORE and cross-language interchange passed. Native pins
are Cedar 4.12.2, OPA 1.23.0, LangGraph 1.2.24 and Agents SDK 0.26.2.
The reviewed GitHub product, portable, interchange, framework, formal
and disposable KedgeFlow workflows succeeded. The scoped PostgreSQL
leaf at `abfe6a403f6bad56c49637b71c64d4ef64d6b69c` remains the
external fixture boundary. M10 cross-host qualification remains
`BLOCKED_REMOTE_ENVIRONMENT`. [Formal run](https://github.com/openkedge/kedgespec/actions/runs/46842767945)
· [Disposable SQL](https://github.com/openkedge/kedgespec/actions/runs/46842767991)

## Invocation reliability

Three baseline reproductions exercised ordinary fixture failures. Throwing
from reasoning publication or duty discovery after execution left
one committed effect and one occupied unit while the wrapper raised.
Throwing from the evidence callback left zero effects and one reserved
unit. The new wrapper reports those separately. Its `invocation`
extension describes phase, native references, authority, liability, duties
and next action. Provider records remain authoritative.

| Boundary | Authoritative state and recovery |
| --- | --- |
| Before/after preparation | Only the exact prepared binding establishes operation state. Inspect it after an interrupted prepare. |
| Before reservation | No new dispatch has occurred through this attempt. An existing hold may be present. |
| After reservation | Read the original hold and retain liability. |
| Evidence acquisition | Failed acquisition prevents this attempt from dispatching. An existing hold remains scoped and subject to its native expiration rules. |
| Approval verification | Rejection or an unmet requirement leaves the target unchanged. Approval state is provider-owned. |
| Before protected admission | Durable dispatch marker requires original-operation inspection after interruption. |
| During effect | Target serialization determines the outcome. Explicit reconciliation fences a marked uncommitted restart before releasing its hold. |
| After commit, before acknowledgment | Report unknown on reply failure. The retained receipt and liability remain queryable under the original identity. |
| After receipt persistence | The receipt is historical evidence. A replay returns the same receipt. |
| Obligation discovery | Report degraded obligation visibility, while durable duties remain linked to the commit. |
| Reasoning publication | Report degraded projection and preserve the authenticated provider outcome. |
| Framework response construction | Recover the original binding through the provider. Transport failure supplies no authority to release or reissue. |

## Provider and approval results

The [configuration flagship](../../examples/extensible-governed-execution/README.md)
uses the public registry, the existing normative vocabulary and native
Cedar. Three public shapes identify installation, qualification and
operation separately. The independent example implements the actual SQLite
mutation outside the canonical evaluator. Operator pins bind the artifact,
profile, qualification, scope and mandatory requirement identities.

The reference provider checks the exact grant, authorized issuer scope and
epoch, operation and mandatory identity, local clock and consumption state.
It commits consumption, resource mutation, receipt and obligation in the
same transaction. Tests cover expiry, revocation, changed workload and
parameters, wrong approving credential, mandatory policy rollover,
rollback and concurrent replay. The real OpenAI Agents SDK Runner and
LangGraph graph both report a pending approval and subsequently commit
a reviewed fixture operation. Mandatory Cedar denial remains effective
even after approval. The fixture references a qualified single host.
Combined approval and aggregate holds, cross-store authority, arbitrary
native effects and cross-host failure domains remain unqualified.

The formal baseline used checksum-pinned TLC 1.7.4, Java 21 and
Z3 4.15.4.0. The four exhaustive TLC configurations explored 1,440,
798, 5,184 and 3,692 distinct states and accepted the five named
mutant controls with their intended invariant violations. The SMT
gate checked two UNSAT results, five SAT controls and a tenet edit
with identical mandatory Cedar artifacts. TLC required a local Java
socket in this environment. These checks cover their stated model domains
and predate the new single-store approval example.

M14 passed 195 local product tests, including nine new guarded execution
tests, the model-free two-framework flagship, and the complete formal
regression gate. The baseline's five Revision 8 peer-review extension
tests passed in a detached clean clone. The merged manifest still
identifies the Revision 7.1 evaluation and its native and historical
model pins. The Revision 8 processing and bounded-composition artifacts
are separately attributable to `450cdca056b5d38674c5b86be5d4dcbe290421c4`.
These checks leave the retained research artifacts in place.
