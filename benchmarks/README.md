# Reproduce the developer-preview evaluation

```sh
python benchmarks/reference.py --rounds 12 --attempts 8 --seed 602718 --out evaluation.json
python research/occupancy_model.py
```

The controlled comparison uses the same deterministic candidate set, policy intent, incident schedule and independent Boolean admissibility oracle for all five configurations. The independently authored configuration includes a deliberately stale harness rollout during the changed revision. Record candidate omission, unknown observation, unsafe proposal, gateway refusal and committed model effect separately. The discretion denominator is the number of admissible candidates per profile. A temporary capacity refusal is not a hard exclusion.

In the recorded 12-wave run, budget exceedances were 6 prompt-only, 8 gateway-only, 6 independently authored, 6 unified static and 0 with aggregate coordination. The deterministic policies produced no prohibited model effect in this workload. The stale independently authored harness omitted 12 admissible alternatives. The coordinated model handled 12 temporary refusals and still completed 36 model effects. These are modeled comparison outcomes without production traffic or an LLM population.

The separate local boundary experiment ran eight actual protected commits, 16 concurrent reservations, eight retained effect verifications and 16 reasoning checks. It observed zero duplicate effects, missing duties, incorrect releases or stale reuses. Its eight valid observation reuses had attributable grounds. Sample latency percentiles and individually labeled capabilities are in the [recorded report](../docs/qualification/preview-evaluation.json). Timing uses a monotonic process-local timer and reports wall-clock milliseconds. Native fixture measurements for KedgeFlow and enterprise performance are outside this experiment.
