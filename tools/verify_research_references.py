"""Verify immutable Revision 7.1 reference bytes and attribute Revision 8 inputs."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVISION_7 = "0fed0b8731ba176b49dc7684e24e3f224c323ca7"
INDEX = "19aafe015e8d728ae42dc98705f0ca43ce3dfe93"
HARNESS = "61b6d743ba704be081bf2cca3b9899a207d59b80"
REVISION_71 = "286180400f581a3c76bbc908d6f82a87d1842c16"
REVISION_8 = "450cdca056b5d38674c5b86be5d4dcbe290421c4"
NATIVE = "93329cadafb2705795300fbb3574cafd86c56cc2"
HISTORICAL = "97ecd67b8e8c44ddf9a9dbe60184259c50113c60"
HISTORICAL_RESULTS = "6a01be0a950819bf14562dda5bc3c7f063246f96"
HASH_ROW = re.compile(r"^\| `([^\s`]+)` \| `([0-9a-f]{64})` \|", re.MULTILINE)


def blob(revision, path):
    return subprocess.check_output(["git", "show", f"{revision}:{path}"], cwd=ROOT)


def sha(content):
    return hashlib.sha256(content).hexdigest()


def verify():
    index = blob(INDEX, "eval/ARTIFACT_INDEX.md").decode()
    sections = re.split(r"^## ", index, flags=re.MULTILINE)
    checks = []
    for section in sections:
        rows = HASH_ROW.findall(section)
        if not rows:
            continue
        number = section.split(".", 1)[0]
        revisions = (HARNESS, REVISION_71) if number == "3" else (REVISION_71,)
        for path, expected in rows:
            for revision in revisions:
                actual = sha(blob(revision, path))
                if actual != expected:
                    raise ValueError(
                        f"Immutable reference differs for {path} at {revision}"
                    )
                checks.append({"commit": revision, "path": path, "sha256": actual})
    if len(checks) != 71:
        raise ValueError(f"Expected 71 immutable reference checks, found {len(checks)}")
    manifest = json.loads(blob(REVISION_71, "eval/manifest.json"))
    if (
        manifest["environment"]["evaluated_commit"] != NATIVE
        or manifest["environment"]["historical_llm_commit"] != HISTORICAL
        or manifest["qualification"] != "PASSED_BOUNDED_RESEARCH"
    ):
        raise ValueError("Revision 7.1 evaluated identity or qualification differs")
    histories = [row for row in checks if re.match(r"^eval/results/e5b?_", row["path"])]
    for row in histories:
        if row["sha256"] != sha(blob(HISTORICAL_RESULTS, row["path"])):
            raise ValueError("historical live-model result differs")
    revision8 = {
        path: sha(blob(REVISION_8, path))
        for path in (
            "eval/contrastive_j4.py",
            "eval/run_e5_llm_pilot.py",
            "eval/verify_distributed_composition.py",
            "eval/results/distributed_composition_bmc.json",
            "eval/test_peer_review_extensions.py",
        )
    }
    return {
        "version": "acac-research-references/1",
        "revision_7_reference": REVISION_7,
        "revision_71": {
            "status": "BOUND_REFERENCES_VERIFIED",
            "harness": HARNESS,
            "snapshot": REVISION_71,
            "native": NATIVE,
            "historical": HISTORICAL,
            "historical_raw_files": len(histories),
            "historical_raw_reference": HISTORICAL_RESULTS,
            "checks": checks,
        },
        "revision_8": {
            "status": "EXTENSION_INPUTS_ATTRIBUTED",
            "source": REVISION_8,
            "inputs": revision8,
            "evaluation_manifest": "Merged publication manifest retains Revision 7.1 identity.",
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = verify()
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"Verified {len(report['revision_71']['checks'])} Revision 7.1 reference checks and attributed Revision 8 inputs"
    )
