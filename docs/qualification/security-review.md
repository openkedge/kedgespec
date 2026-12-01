# Preview security and dependency triage

The review covered the local protected-writer profile and the stateless OPA integration. The workspace owner, approval endpoint, enrollment authority, issuer keys, target SQLite writer, and authoritative clock are trusted. The host must enforce workspace access and assign reasoning views. [Trust model](../../SECURITY.md)

| Surface | Review outcome |
| --- | --- |
| YAML and expressions | Safe YAML construction, closed typing and expression depth limits bound the declared language. Run parsing of externally supplied files under host resource limits. |
| Modules and locks | Resolved module paths stay within the authoring root. Locks bind dependency bytes, provider capabilities and execution config. Non-mapping lock documents now fail with a validation error. |
| Provider executable and output | The native OPA test uses a checksum-verified binary. The CLI checks version and assumes an operator-controlled executable path. OPA decisions now reject extra fields, duplicate rule identities and malformed rule collections. Optional dependency installation remains distinct from provider qualification. |
| Deployment and artifact substitution | Approval binds the exact plan. Installation revalidates artifact bytes, active generation, and configuration. Unknown provider adoption stays unresolved. |
| SQLite and workspace integrity | The protected effect test assumes filesystem access controls, authoritative state, and one target writer. A privileged file or database writer is outside its trust boundary. |
| Identity and disclosure | Admission verifies the exact actor/workload, revocation, operation binding, and qualified evidence. The reasoning service host must assign tenant, principal and scopes. |
| Replay, release and durable obligations | Acknowledgment loss and replay resolve against the original receipt. Uncertain operations retain liability. A verified recovery releases recorded occupancy and preserves duty history. |

The initial build-tool inventory identified one setuptools advisory affecting legacy Windows wheel installation. The candidate build now requires setuptools 84.1.0 and a rescan found no known advisories for that resolved build set. [Maintainer advisory](https://github.com/pypa/setuptools/security/advisories/GHSA-xmj3-9gf7-h52w), [Initial build scan](dependencies/build-tools-preupgrade-audit.json), [Updated build scan](dependencies/build-tools-audit.json)

pip-audit 2.10.1 reported no known advisories in the eight pinned research dependencies or the 45 resolved runtime dependencies including optional extras. These results cover the queried Python packages and versions. The scan did not cover the host, bundled native code, the OPA or KedgeFlow dependency trees, or remote credential custody. [Research inventory](dependencies/research.json), [Runtime inventory](dependencies/preview-runtime.json), [Build inventory](dependencies/build-tools.json), [Research scan](dependencies/research-audit.json), [Runtime scan](dependencies/preview-runtime-audit.json)
