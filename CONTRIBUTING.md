# Contributing to KedgeSpec

KedgeSpec is licensed under Apache 2.0. Discuss a proposed change to normative behavior alongside a concrete input and expected judgments. Update the relevant specification, schema, and executable cases together. Document design decisions under `docs/decisions/`. Keep provider behavior and runtime assumptions out of the core evaluator unless the semantics explicitly depend on them.

Install the package in a Python 3.11+ virtual environment and run:

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
python examples/autonomous-sre/demo.py
```

Unit tests cover the input, evaluation and CLI profile. Conformance cases exercise the research properties in the assurance model. When changing serialized output, verify that canonical normalization and judgment references still work through the installed CLI.
