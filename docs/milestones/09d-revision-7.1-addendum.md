# Revision 7.1 assurance addendum

| Identity | Exact reference |
| --- | --- |
| Frozen Revision 7 artifact | `0fed0b8731ba176b49dc7684e24e3f224c323ca7` |
| Reviewed clean Revision 7 evaluation artifact | `09e54e5f36b4f953f26c6844dca3975226008a2b` |
| Revision 7.1 harness | `24e93132ea3327410f9db705abd2d236fb9d3fd4` |
| Evaluated implementation | KedgeSpec 0.8.0a4 at `93329cadafb2705795300fbb3574cafd86c56cc2` |

M12 reverified the frozen Revision 7 retained hashes, 720 historical episodes,
all four byte-identical retained tables, and the clean Linux run's exact
outcomes and E3/E6 invariants. The [publication freeze](09d-publication-freeze.md)
continues to identify that separate release.

The Revision 7.1 `eval/run_all.py` process stopped before execution on an
f-string syntax error at `eval/process_results.py:264`. The individual E6
driver ran from the unchanged Revision 7.1 checkout using the inherited
lock and pinned implementation. The run used four separate OS processes
over loopback with durable SQLite and trusted fixture observations. The
captured standalone E6 JSON is not a regenerated publication archive.

| Standalone results | Observed |
| --- | --- |
| Revocation and mandatory rollover | 20/20 post-revocation refusals, 20/20 incompatible rollovers refused, 10/10 compatible tenet-only actions admitted |
| Concurrency and lost acknowledgments | 80 requests in 20 rounds, peak occupancy 3 of 3, all 5 dropped replies reconciled, zero duplicate commits |
| Non-commit fencing and consumable authority | 20/20 late actions fenced, zero double admits in 20 single-use races |
| Durable effect-to-duty continuity | 20/20 duties fulfilled on time with verified original outcome chains |
| Revision 7.1 accounting and recovery | All 30 F8 assertions true across restart, recovery credit, integer bounds, and terminal hold non-reuse |

Full Revision 7.1 regeneration remains blocked by the reporting error.
This addendum records a bounded single-host E6 execution. Production
telemetry provenance and cross-host operating conditions were outside its
test scope.
