# Agent Controls as Code revision 5 evaluation artifact

The [reproduction guide](README.md) defines the protocol and commands. The [research qualification report](../docs/milestones/09a-research-qualification.md) records the baseline, current evidence, and limitations.

The retained [Revision 4 data](historical/revision4) are byte copies of the evaluation outputs tracked at `f56f561ce08b548b8b091e971df9fbe70504a5c3`. The original evaluation harness is available at that checkout. Its hardcoded output path and cached extraction are historical behavior. The separate [Revision 5 draft data](historical/revision5-draft) preserve the incoming worktree evidence before the matched-workload correction. They have no separately published harness commit. Compare each environment and seed manifest before reusing results in a manuscript.

The corrected protocol keeps the evaluated implementation at M7. The SCC choice adapter, generalized reference witness checks and the independent accounting oracle are experimental code. The finite Cedar verifier, actual local protected operations and native receipts exercise the pinned implementation within their documented boundaries. A disposable KedgeFlow SQL workflow is historical evidence for an external profile, separate from this evaluation. [Historical SQL qualification](https://github.com/openkedge/kedgespec/actions/runs/46504648464)
