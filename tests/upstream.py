"""Compare real upstream suites with the bundled engines. See README for setup.

Only the native baselines get Mocha or pytest. Run each full suite unchanged,
with one broken assertion, then with the original bytes restored.
"""
import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import venv
from xml.etree import ElementTree as ET


@dataclass(frozen=True)
class Project:
    repo: str
    tag: str
    sha256: str
    tests: int
    file: str
    correct: str
    broken: str

    @property
    def directory(self):
        return self.repo.split("/")[-1] + "-" + self.tag.removeprefix("v")


PROJECTS = (
    Project("d3/d3-format", "v3.1.0", "72b66a074fd5d0963401c5ff82d7460dea7bbbecbc52dca61b9ddcd7ff8cc374",
            154, "test/format-test.js", '" >-d"', '" >-X"'),
    Project("d3/d3-color", "v3.1.0", "a038849cdbfb95f2b6d7f3de5be5e964c24611b999d67bc95aa4b54f095419ac",
            170, "test/rgb-test.js", '"rgb(255, 228, 181)"', '"rgb(254, 228, 181)"'),
    Project("pypa/packaging", "25.0", "15b6ba95eb12d8f99dcf215ea37cbea16812ef28358e8ef3d9344acb827acac1",
            26948, "tests/test_utils.py", '== "-not-legal"', '== "-still-not-legal"'),
)


def unpack(project, root, archives):
    if archives:
        data = (archives / (project.directory + ".tar.gz")).read_bytes()
    else:
        url = f"https://codeload.github.com/{project.repo}/tar.gz/refs/tags/{project.tag}"
        data = subprocess.check_output(["curl", "-fsSL", "--max-time", "60", "--retry", "2", url])
    if hashlib.sha256(data).hexdigest() != project.sha256:
        raise ValueError(f"Unexpected source archive for {project.repo}@{project.tag}")
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(root, filter="data")
    return root / project.directory


def run(args, cwd, env, code=0):
    result = subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True, timeout=150)
    if result.returncode != code:
        raise RuntimeError(f"{args} exited {result.returncode}, expected {code}\n"
                           f"{result.stdout[-2000:]}\n{result.stderr[-2000:]}")
    return result


def builtin(binary, cwd, env, args, failure):
    result = run([binary, "--json", "--github", "--builtin", *args], cwd, env, int(bool(failure)))
    [row] = json.loads(result.stdout)["results"]
    [attempt] = row["attempts"]
    assert row["check"]["engine"] == "builtin" and not attempt["truncated"]
    assert row["status"] == ("fail" if failure else "pass"), row
    if failure:
        file, line = failure
        location = row["location"]
        assert (location["file"], location["line"]) == failure, location
        assert f"file={file},line={line}" in result.stderr, result.stderr
    return attempt


def compare_mocha(project, cwd, env, binary, failure):
    pattern = "test/**/*-test.js"
    native = run([shutil.which("mocha"), pattern, "--reporter", "json"], cwd, env, int(bool(failure)))
    report = json.loads(native.stdout)
    stats = report["stats"]
    failed = int(bool(failure))
    assert (stats["tests"], stats["passes"], stats["failures"], stats["pending"]) == (
        project.tests, project.tests - failed, failed, 0), stats
    if failure:
        [error] = report["failures"]
        assert f"{failure[0]}:{failure[1]}:" in error["err"]["stack"], error
    attempt = builtin(binary, cwd, env, ["mocha", pattern], failure)
    out = attempt["stdout"]
    totals = dict(re.findall(r"^ℹ (\w+) (\d+)$", out, re.M))
    assert [int(totals[k]) for k in ("tests", "pass", "fail", "cancelled", "skipped", "todo")] == [
        project.tests, project.tests - failed, failed, 0, 0, 0], totals
    # Both D3 suites have flat test titles. Compare every name and verdict,
    # ignoring Node's extra file headings and repeated failure diagnostics.
    actual = Counter(re.findall(r"^  ([✔✖]) (.+) \([\d.]+ms\)$", out, re.M))
    expected = Counter((symbol, case["fullTitle"]) for symbol, key in (("✔", "passes"), ("✖", "failures"))
                       for case in report[key])
    assert expected == actual, (expected - actual, actual - expected)
    return stats["passes"], stats["pending"]


def compare_python_cases(suite, cwd, env, binary, failure):
    # The full list is several MiB. Capture stdout from the clean interpreter
    # before the CLI's report size limit, without changing the test sources.
    recorder = cwd.parent / "recorder"
    recorder.mkdir(exist_ok=True)
    wrapper = recorder / "python3"
    wrapper.write_text('#!/bin/sh\nexec "$INTERPRETER" "$@" > "$CASE_LOG"\n')
    wrapper.chmod(0o755)
    log = recorder / "cases.txt"
    observed = dict(env, INTERPRETER=shutil.which("python3", path=env["PATH"]), CASE_LOG=str(log),
                    PATH=str(recorder) + os.pathsep + env["PATH"])
    attempt = builtin(binary, cwd, observed, ["pytest", "tests"], failure)
    actual = Counter(line for line in log.read_text().splitlines() if line.startswith(("PASS ", "SKIP ")))
    actual.update(line for line in attempt["stderr"].splitlines() if line.startswith("FAIL "))

    expected = Counter()
    for case in suite.findall("testcase"):
        package, module, *classes = case.get("classname").split(".")
        assert package == "tests"
        name = "::".join([module + ".py", *classes, case.get("name")])
        if case.find("failure") is not None:
            expected[f"FAIL {name}"] += 1
        elif (skip := case.find("skipped")) is not None:
            expected[f"SKIP {name} {skip.get('message')}"] += 1
        else:
            expected[f"PASS {name}"] += 1
    assert expected.total() == int(suite.get("tests"))
    assert actual == expected, ((expected - actual).most_common(3), (actual - expected).most_common(3))


def compare_pytest(project, cwd, env, binary, failure):
    # Prefer the source under test over the copy of packaging in pytest's dependencies.
    common = str(cwd / "src") + os.pathsep
    native = dict(env, PYTHONPATH=common + str(Path(importlib.util.find_spec("pytest").origin).parents[1]))
    bundled = dict(env, PYTHONPATH=common + str(cwd.parent / "helpers"))
    for engine, present in ((native, True), (bundled, False)):
        run(["python3", "-c", "import importlib.util, packaging, pretend; from pathlib import Path; "
             "assert Path(packaging.__file__).resolve() == Path('src/packaging/__init__.py').resolve(); "
             f"assert bool(importlib.util.find_spec('pytest')) == {present}"], cwd, engine)
    xml = cwd.parent / "native.xml"
    args = ["pytest", "-q", "tests"]
    run(["python3", "-m", *args, f"--junitxml={xml}"], cwd, native, int(bool(failure)))
    suite = ET.parse(xml).find("testsuite")
    failed = int(bool(failure))
    skipped = int(suite.get("skipped"))
    assert int(suite.get("tests")) == project.tests
    assert (int(suite.get("failures")), int(suite.get("errors"))) == (failed, 0)
    assert skipped == (1 if sys.platform == "darwin" else 0), suite.attrib
    passed = project.tests - failed - skipped
    attempt = builtin(binary, cwd, bundled, args, failure)
    totals = f"{passed} passed, {failed} failed, {skipped} skipped, 0 xfailed, 0 xpassed"
    assert attempt["stdout"].splitlines()[-1] == totals, attempt["stdout"][-500:]
    if failure:
        [case] = suite.findall("testcase[failure]")
        assert f"{failure[0]}:{failure[1]}:" in case.find("failure").text
        assert f"FAIL {Path(failure[0]).name}::{case.get('name')}" in attempt["stderr"]
    compare_python_cases(suite, cwd, bundled, binary, failure)
    return passed, skipped


def compare(project, root, args, env):
    cwd = unpack(project, root, args.archives)
    env = dict(env, GITHUB_WORKSPACE=str(cwd))
    if project.file.endswith(".py"):
        compare_suite = compare_pytest
    else:
        compare_suite = compare_mocha
        run(["node", "--input-type=commonjs", "-e",
             "require('node:assert/strict').throws(() => require.resolve('mocha'), {code:'MODULE_NOT_FOUND'})"],
            cwd, env)
    file = cwd / project.file
    original = file.read_bytes()
    needle = project.correct.encode()
    assert original.count(needle) == 1
    line = original[:original.index(needle)].count(b"\n") + 1
    for stage in ("clean", "broken", "restored"):
        failure = None
        if stage == "broken":
            file.write_bytes(original.replace(needle, project.broken.encode()))
            failure = (project.file, line)
        elif stage == "restored":
            file.write_bytes(original)
        passed, skipped = compare_suite(project, cwd, env, args.binary, failure)
        detail = f", 1 failed at {project.file}:{line}" if failure else ""
        print(f"{project.directory} {stage}: both runners {passed} passed, {skipped} skipped{detail}; "
              f"{project.tests} matching test names and outcomes", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path(__file__).resolve().parent.parent / "theranos")
    parser.add_argument("--archives", type=Path, help="Use local, checksum-verified source archives instead of curl")
    args = parser.parse_args()
    args.binary = args.binary.resolve(strict=True)
    if not __debug__ or sys.version_info < (3, 12):
        parser.error("use Python 3.12+ with assertions enabled")
    if not all(shutil.which(tool) for tool in ("mocha", "node")) or not all(
        importlib.util.find_spec(module) for module in ("pytest", "pretend")
    ):
        parser.error("requires Node 24, Mocha 9, pytest and pretend; see README")
    print("Theranos", subprocess.check_output([args.binary, "--version"], text=True).strip(),
          "· Node", subprocess.check_output(["node", "--version"], text=True).strip(),
          "· Mocha", subprocess.check_output(["mocha", "--version"], text=True).strip(),
          "· Python", sys.version.split()[0], "·",
          subprocess.check_output([sys.executable, "-m", "pytest", "--version"], text=True).strip(), flush=True)
    with tempfile.TemporaryDirectory(prefix="theranos-upstream-") as folder:
        root = Path(folder).resolve()
        # Run the test projects with a minimal environment, a clean interpreter
        # and no framework on PATH. Only the baseline sees its native runner.
        venv.create(root / "runtime", with_pip=False, symlinks=True)
        tools = root / "runtime/bin"
        (tools / "node").symlink_to(Path(shutil.which("node")).resolve())
        (root / "helpers").mkdir()
        shutil.copyfile(importlib.util.find_spec("pretend").origin, root / "helpers/pretend.py")
        env = {"PATH": str(tools) + os.pathsep + os.defpath, "HOME": str(root), "NO_COLOR": "1",
               "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
        for project in PROJECTS:
            compare(project, root, args, env)


if __name__ == "__main__":
    main()
