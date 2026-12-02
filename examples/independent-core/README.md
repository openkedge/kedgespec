# Independent portable interpreter

This internally developed JavaScript adapter implements the bounded snapshot behavior of the published portable specification. It uses Node's standard library and the public JSON runner contract. It covers default denial, hard constraints, Boolean evidence, outstanding requirement IDs and structured pairwise preferences. The projection cases exercise a mandatory coverage gap and separate the gateway's mandatory representation from advisory guidance. Other profiles and scenarios return `UNSUPPORTED`.

```sh
python3 conformance/run.py --implementation independent-js/0.1 --profile PROJECTION \
  --output independent-report.json -- node examples/independent-core/adapter.mjs
```

The closure runs 11 CORE vectors and two PROJECTION vectors. This is a bounded implementation demonstration. Independent third-party certification remains a separate activity. [Portable profile and protocol](../../conformance/README.md)
