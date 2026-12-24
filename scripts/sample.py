"""Export the CLI's examples and observed results for the interactive guide.

    python3 scripts/sample.py > demo.json

Only export the checked-in examples and their portable reproduction commands.
Keep environment details, timing and absolute paths out of the page.
"""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def capture(*args, code=0):
    result = subprocess.run(
        [ROOT / "theranos", "--json", *args], cwd=ROOT, capture_output=True,
        text=True, timeout=90,
    )
    if result.returncode != code:
        raise RuntimeError(result.stderr or result.stdout)
    return json.loads(result.stdout)


def overflow():
    example = ROOT / "examples/overflow"
    manifest = (example / "theranos.json").read_text(encoding="utf-8")
    report = capture("--shrink", "-k", "seed 42", "examples/overflow", code=1)
    first, second = report["results"]
    proof = second["counterexample"]
    if (first["status"], second["status"], proof["original"], proof["sample"]["args"]) != (
            "pass", "fail", ["841"], ["256"]):
        raise RuntimeError("Unexpected overflow result")
    if not proof["replay"].endswith(" examples/overflow/theranos.json"):
        raise RuntimeError("Expected a repository-relative replay command")
    for trial in proof["trials"]:
        n = int(trial["args"][0])
        if trial["outcome"] != ("differ" if n > 255 else "agree"):
            raise RuntimeError("Unexpected reduction trial")
    native = capture("-f", "blood", "examples/overflow/blood", "--", "--engine", "vm", "--seed", "0", code=1)
    evidence = native["results"][0]["attempts"][0]["blood"]
    if not (evidence["original"].endswith("_310") and evidence["reduced"].endswith("_256")
            and evidence["rerun"].startswith("blood test --replay ")):
        raise RuntimeError("Unexpected Blood counterexample")
    return {
        "manifest": manifest.strip(),
        "property": (example / "blood/src/batch_tests.blood").read_text(encoding="utf-8").strip(),
        "bloodReplay": evidence["rerun"],
        "original": proof["original"][0],
        "trials": proof["trials"],
        "replay": proof["replay"],
        "sample": proof["sample"],
    }


def sample():
    report = capture("demo", code=1)
    cases = {}
    for row in report["results"]:
        check = row["check"]
        value = row["attempts"][0]["stdout"].strip()
        case = cases.setdefault(check["name"], {
            "name": check["name"], "type": check["blood_type"],
            "args": check["run"][-2:], "expected": check["expected"]["stdout"],
            "output": {},
        })
        if row["status"] not in ("pass", "fail") or not value.lstrip("-").isdigit():
            raise RuntimeError(f"Bad demo result: {row!r}")
        case["output"][check["target"]] = value
    if len(cases) != 4 or report["passed"] != 11 or report["failed"] != 1:
        raise RuntimeError("Demo did not produce the expected missing cent")
    blood = (ROOT / "examples/blood/src/ledger_tests.blood").read_text(encoding="utf-8")
    names = dict(re.findall(r'^test "\[([ABO]+[+-])\] (.+?)"', blood, re.MULTILINE))
    types = capture("types")
    if set(names) != {item["id"] for item in types}:
        raise RuntimeError("Missing a native blood type example")
    examples = ROOT / "examples/standalone"
    runners = capture("frameworks")
    return {
        "version": report["version"],
        "runners": [item["id"] for item in runners],
        "catalog": [{key: item[key] for key in ("id", "name", "builtin", "fetch")} for item in runners],
        "types": types,
        "names": names,
        "tests": {group: f'test "[{group}] {body}' for group, body in
                  re.findall(r'^test "\[([ABO]+[+-])\] (.+?^})', blood, re.MULTILINE | re.DOTALL)},
        "examples": {f.name: f.read_text(encoding="utf-8").strip() for f in sorted(examples.glob("*"))
                     if f.is_file() and f.suffix in {".c", ".cpp", ".swift", ".go", ".rb", ".rs", ".py", ".mjs", ".ts"}},
        "cases": list(cases.values()),
        "overflow": overflow(),
    }


if __name__ == "__main__":
    print(json.dumps(sample(), indent=2, ensure_ascii=False))
