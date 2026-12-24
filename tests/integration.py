"""Black-box tests. Run from a clean checkout with `make verify`."""
import json
import os
import runpy
import selectors
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "theranos"
FILES = ROOT / "examples" / "standalone"


class Runner(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="theranos integration ")
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name)

    def write(self, name, value):
        path = self.cwd / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
        return path

    def cli(self, *args, code=0, cwd=None, stdin=None, **env):
        result = subprocess.run(
            [BIN, *args], cwd=cwd or self.cwd, capture_output=True, text=True,
            input=stdin, env={**os.environ, **env}, timeout=150,
        )
        self.assertEqual(result.returncode, code, f"{args}\n{result.stdout}\n{result.stderr}")
        return result

    def report(self, *args, **kwargs):
        result = self.cli("--json", *args, **kwargs)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_default_manifest_and_filters(self):
        result = self.report(cwd=ROOT)
        self.assertEqual((result["passed"], result["failed"]), (12, 0))
        selected = self.report("-k", "missing CENT", ROOT)
        self.assertEqual(selected["total"], 2)
        self.assertTrue(all(r["status"] == "pass" for r in selected["results"]))
        self.cli("-k", "no such test", ROOT, code=2)

    @unittest.skipUnless(shutil.which("ruby"), "demo needs Ruby")
    def test_demo_loses_exactly_one_cent(self):
        result = self.report("demo", code=1)
        self.assertEqual(result["passed"], 11)
        [failed] = [r for r in result["results"] if r["status"] == "fail"]
        self.assertEqual(failed["check"]["target"], "JavaScript")
        self.assertIn("9007199254740992", failed["attempts"][0]["reason"])

    def test_direct_and_arguments(self):
        value = "one 'drop' ; touch SHOULD_NOT_EXIST $(echo hi) 🩸"
        report = self.report("--", sys.executable, "-c", "import sys; print(sys.argv[1])", value)
        self.assertEqual(report["results"][0]["attempts"][0]["stdout"], value + "\n")
        self.assertFalse((self.cwd / "SHOULD_NOT_EXIST").exists())
        self.assertIn("hello from a direct command", self.cli("--", "printf", "%s", "hello from a direct command").stdout)
        self.assertIn("Bundled jest:", self.cli("--builtin", "jest", "--help").stdout)
        self.cli("--", code=2)
        self.cli("test.py", "--", "true", code=2)

    def test_exec_is_a_process_replacement(self):
        script = ("import os,sys\n"
                  "print(os.getpid(), flush=True)\n"
                  "sys.stdout.buffer.write(sys.stdin.buffer.read())\n"
                  "sys.stderr.buffer.write(os.fsencode(sys.argv[1])+b'\\x1b[0m')\n"
                  "sys.exit(42)")
        arg = "literal ; $(echo 123) --json β"
        data = bytes(range(256)) * 512
        with subprocess.Popen([BIN, "exec", "--", sys.executable, "-c", script, arg],
                              cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            out, err = process.communicate(data, timeout=10)
            self.assertEqual(process.returncode, 42, err)
            self.assertEqual(out, f"{process.pid}\n".encode() + data)
            self.assertEqual(err, arg.encode() + b"\x1b[0m")
        self.cli("exec", "sh", "-c", "kill -TERM $$", code=-15)
        self.cli("exec", "missing-theranos-executable", code=127)
        self.cli("exec", "./missing-executable", code=127)
        self.write("no permission", "#!/bin/sh\n")
        self.cli("exec", "./no permission", code=126)
        self.cli("exec", code=2)
        self.cli("--json", "exec", "true", code=2)
        self.assertIn("Usage:", self.cli("exec", "--help").stdout)

    def test_exec_prefers_the_project_runner_with_no_added_flags(self):
        for tool, directory in [("pytest", ".venv/bin"), ("jest", "node_modules/.bin"),
                                ("vitest", "node_modules/.bin"), ("phpunit", "vendor/bin")]:
            wrapper = self.write(f"{directory}/{tool}", '#!/bin/sh\nprintf "%s\\n" "$@"\nexit 5\n')
            wrapper.chmod(0o755)
            result = self.cli("exec", tool, "--help", "-k", "one drop", "--", "", code=5)
            self.assertEqual(result.stdout, "--help\n-k\none drop\n--\n\n")
            self.assertEqual(result.stderr, "")

    def test_doctor_checks_the_actual_engine_without_running_it(self):
        self.write("test.sh", "touch ran")
        self.write("case.test.js", "test('ok', () => {});")
        result = self.report("--builtin", "doctor", "case.test.js", "test.sh")
        self.assertEqual([r["program"] for r in result], ["node", "sh"])
        self.assertTrue(all(r["ready"] for r in result))
        self.assertFalse((self.cwd / "ran").exists())
        [absent] = self.report("doctor", "--", "missing-executable", code=1)
        self.assertFalse(absent["ready"])
        self.cli("doctor", "-f", "shell", "test.sh", code=1)
        self.write("theranos.json", {"suites": [{"run": ["sh", "-c", "exit 127"], "expect": {"exit": 127}}]})
        self.assertEqual(self.report()["results"][0]["status"], "pass")

    def test_one_stream_reaches_every_target_and_repeat(self):
        case = "one 'drop' $(touch rogue)\n$HOME λ\n"
        self.write("theranos.json", {"panels": [{
            "name": "stdin", "reference": "cat",
            "targets": [
                {"name": "cat", "run": ["cat"]},
                {"name": "python", "run": [sys.executable, "-c", "import sys;sys.stdout.write(sys.stdin.read())"]},
                {"name": "c", "framework": "c", "args": ["echo.c"]},
            ],
            "samples": [{"name": "round trip"}, {"name": "literal", "stdout": case}],
        }]})
        self.write("echo.c", "#include <stdio.h>\nint main(void){int c;while((c=getchar())!=EOF)putchar(c);}\n")
        self.write("one drop.txt", case)
        for arg in ["one drop.txt", "-"]:
            result = self.report("--input", arg, "--repeat", "3", "-j", "2", stdin=case)
            self.assertEqual(result["passed"], 6)
            for row in result["results"]:
                self.assertEqual(row["check"]["stdin_bytes"], len(case.encode()))
                self.assertEqual([a["stdout"] for a in row["attempts"]], [case] * 3)
        self.assertFalse((self.cwd / "rogue").exists())
        self.cli("--watch", "--input", "-", code=2)
        self.cli("--input", "missing", "--", "touch", "rogue", code=2)
        self.assertFalse((self.cwd / "rogue").exists())
        self.write("payload", "").write_bytes(bytes(range(256)))
        self.cli("--input", "payload", "--html", "payload", "--", "cat", code=2)
        binary = self.report("--input", "payload", "--", sys.executable, "-c",
                             "import sys;assert sys.stdin.buffer.read()==bytes(range(256))")
        self.assertEqual(binary["passed"], 1)

    def test_inline_stdin_is_literal_private_and_distinct_from_args(self):
        secret = "private-sample-123\nline 2\x00λ"
        self.write("theranos.json", {
            "suites": [{"run": ["cat"], "stdin": "", "expect": {"stdout": ""}}],
            "panels": [{"name": "lengths", "targets": [
                {"run": [sys.executable, "-c", "import sys;print(sys.argv[1],len(sys.stdin.buffer.read()))"]}],
                "samples": [{"name": "length", "stdin": secret, "args": ["bytes"], "stdout": f"bytes {len(secret.encode())}"},
                            {"name": "empty", "stdin": "", "args": ["bytes"], "stdout": "bytes 0"}]}],
        })
        result = self.report("--html", "report.html", "--junit", "report.xml")
        self.assertEqual(result["passed"], 3)
        plan = self.report("list")
        self.assertEqual([check["stdin_bytes"] for check in plan["checks"]], [0, len(secret.encode()), 0])
        self.assertNotIn("private-sample-123", json.dumps(plan))
        self.assertNotIn("private-sample-123", json.dumps(result))
        for file in ("report.html", "report.xml"):
            self.assertNotIn("private-sample-123", (self.cwd / file).read_text())
        self.cli("--input", "-", code=2, stdin="conflict")
        self.write("theranos.json", {"suites": [
            {"run": ["no-such-theranos-executable"], "stdin": "", "expect": {"exit": 127}}]})
        self.assertEqual(self.report(code=1)["results"][0]["status"], "error")

    def test_watch_reruns_after_an_edit_and_ignores_its_reports(self):
        self.write("sum.test.sh", "exit 0\n")
        with subprocess.Popen([BIN, "--watch", "--html", "run.html"], cwd=self.cwd,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            try:
                with selectors.DefaultSelector() as sel:
                    sel.register(proc.stdout, selectors.EVENT_READ)
                    def until(marker):
                        deadline = time.monotonic() + 8
                        seen = b""
                        while marker not in seen:
                            self.assertTrue(sel.select(max(0, deadline - time.monotonic())), seen)
                            chunk = os.read(proc.stdout.fileno(), 8192)
                            self.assertTrue(chunk, seen)
                            seen += chunk
                        return seen
                    self.assertIn(b"1 passed", until(b"Watching 1 files"))
                    self.write("sum.test.sh", "exit 13\n")
                    self.assertIn(b"received 13", until(b"Watching 1 files"))
                    self.assertFalse(sel.select(0.8))
            finally:
                proc.terminate()
                proc.wait(timeout=3)

    def test_init_is_exclusive_and_portable(self):
        self.cli("init")
        src = (self.cwd / "theranos.json").read_text()
        self.cli("init", code=2)
        self.assertEqual((self.cwd / "theranos.json").read_text(), src)
        self.assertEqual(self.report(self.cwd / "theranos.json", cwd=ROOT)["passed"], 8)

    def test_discovery_is_bounded_and_list_does_not_execute(self):
        self.write("backend/test_calc.py", "def test_add(): assert 20 + 22 == 42\n")
        self.write("client/package.json", {"scripts": {"test": "vitest run"}})
        self.write("client/a.test.ts", 'import { expect, test } from "vitest"; test("x", () => expect(1).toBe(1))')
        self.write("tools/test_smoke.sh", "touch ran\n")
        self.write("node_modules/oh-no/test_bomb.sh", "exit 4")
        self.write(".venv/skip_test.rb", "exit 1")
        (self.cwd / "link").symlink_to(self.cwd, target_is_directory=True)
        plan = self.report("--builtin", "list")
        self.assertEqual(len(plan["checks"]), 3)
        self.assertFalse((self.cwd / "ran").exists())
        self.assertEqual(self.report("--builtin")["passed"], 3)
        self.assertTrue((self.cwd / "ran").exists())
        self.cli("init")
        self.assertEqual(len(json.loads((self.cwd / "theranos.json").read_text())["suites"]), 3)

    def test_custom_package_hooks_and_named_unittest_cases(self):
        self.write("package.json", {"scripts": {"pretest": "echo preparing", "test": "vitest"}})
        self.assertEqual(self.report("list")["checks"][0]["run"], ["npm", "run", "test"])
        self.write("test.py", "import unittest\nclass Sum(unittest.TestCase):\n"
                             "    def test_pass(self): pass\n    def test_fail(self): self.fail('no')\n")
        self.report("unittest", "test.Sum.test_pass")
        self.report("unittest", "test.Sum.test_fail", code=1)
        self.report("unittest", "discover", "-p", "test.py", code=1)

    def test_discovery_handles_runner_arguments_without_installation(self):
        self.write("package.json", {"scripts": {"test": "vitest run --no-isolate -t refund"}})
        self.write("billing.test.js", "test('refund',()=>expect(0).toBe(0)); test('another',()=>expect(1).toBe(2))")
        result = self.report("--builtin")
        self.assertEqual(result["results"][0]["check"]["engine"], "builtin")
        self.assertIn("refund", result["results"][0]["attempts"][0]["stdout"])
        self.cli("--builtin", "vitest", "--run", code=1)
        self.write("package.json", {"scripts": {"test": "vitest run theranos.test.ts"}})
        self.assertEqual(self.report("list")["checks"][0]["run"], ["vitest", "run", "theranos.test.ts"])
        for script in ["vitest run && echo hi", "vitest run --exclude '*.test.js'", "jest $FLAGS"]:
            self.write("package.json", {"scripts": {"test": script}})
            self.assertEqual(self.report("list")["checks"][0]["run"], ["npm", "run", "test"])

    def test_catalog_has_matching_smoke_tests_and_editor_schema(self):
        catalog = self.report("frameworks")
        ids = [item["id"] for item in catalog]
        self.assertEqual(set(ids), set(runpy.run_path(ROOT / "tests/native.py")["SPECS"]))
        schema = json.loads((ROOT / "theranos.schema.json").read_text())
        self.assertEqual(schema["$defs"]["suite"]["properties"]["framework"]["enum"], ids)
        self.write("theranos.json", {"$schema": "./theranos.schema.json", "suites": [{"run": ["true"]}]})
        self.assertEqual(self.report()["passed"], 1)

    def test_broken_manifests_never_run_partial_commands(self):
        self.cli(code=2)
        for spec in [
            '{"suites":[', '{"suites":[],"suites":[]}', {},
            {"suites": [{"run": []}]},
            {"suites": [{"run": ["echo"], "framework": "go"}]},
            {"suites": [{"run": ["touch", "ran"]}, {"run": ["echo"], "timeot_ms": 1}]},
            {"suites": [{"framework": "unknown"}]},
            {"suites": [{"run": ["echo", "\x00"]}]},
            {"suites": [{"run": ["touch", "ran"], "expect": {"exot": 0}}]},
            {"suites": [{"name": "x", "run": ["echo"]}, {"name": "x", "run": ["echo"]}]},
        ]:
            self.write("theranos.json", spec)
            self.cli(code=2)
        self.assertFalse((self.cwd / "ran").exists())

    def test_deadline_bad_executable_and_signal_keep_siblings(self):
        self.write("theranos.json", {"suites": [
            {"name": "slow", "run": ["sh", "-c", "echo partial; sleep 10"], "timeout_ms": 180},
            {"name": "absent", "run": ["missing-theranos-executable"]},
            {"name": "dead", "run": ["sh", "-c", "kill -TERM $$"]},
            {"name": "live", "run": ["printf", "ok"]},
        ]})
        report = self.report("-j", "2", code=1)
        self.assertEqual([r["status"] for r in report["results"]], ["timeout", "error", "error", "pass"])
        self.assertEqual(report["results"][0]["attempts"][0]["stdout"], "partial\n")
        self.assertEqual(report["results"][2]["attempts"][0]["signal"], 15)
        self.assertLess(report["duration_ms"], 5000)

    def test_repeat_never_retries_to_green(self):
        self.write("flaky.test.sh", "if test -e marker; then exit 0; fi\ntouch marker\nexit 1\n")
        report = self.report("--repeat", "3", "flaky.test.sh", code=1)
        self.assertEqual((report["flaky"], report["failed"]), (1, 1))
        self.assertEqual([a["exit"] for a in report["results"][0]["attempts"]], [1, 0, 0])

    def test_fail_fast_reports_skips_and_reruns_current_commands(self):
        suites = [{"name": name, "run": ["sh", "-c", cmd]} for name, cmd in [
            ("first", "exit 0"), ("second", "exit 42"), ("last", "touch marker")]]
        self.write("theranos.json", {"suites": suites})
        report = self.report("--fail-fast", "-j", "1", "--json-file", "run.json",
                             "--junit", "run.xml", "--html", "run.html", code=1)
        self.assertEqual((report["passed"], report["failed"], report["skipped"]), (1, 1, 1))
        self.assertFalse((self.cwd / "marker").exists())
        self.assertEqual(ET.parse(self.cwd / "run.xml").getroot().attrib["skipped"], "1")
        self.assertIn("SKIPPED", (self.cwd / "run.html").read_text())
        self.assertEqual(report, json.loads((self.cwd / "run.json").read_text()))
        report["results"][1]["check"]["run"] = ["touch", "rogue"]
        self.write("run.json", report)
        suites[1]["run"] = ["true"]
        self.write("theranos.json", {"suites": suites})
        selected = self.report("--rerun-failed", "run.json", "--json-file", "run.json")
        self.assertEqual(selected["passed"], 2)
        self.assertTrue((self.cwd / "marker").exists())
        self.assertFalse((self.cwd / "rogue").exists())
        self.cli("--rerun-failed", "run.json", code=2)
        self.cli("--html", "a", "--json-file", "./a", code=2)

    def test_blood_types_shards_and_filtered_references(self):
        self.assertEqual([t["id"] for t in self.report("types")],
                         ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"])
        shards = [self.report("list", "--shard", s, ROOT)["checks"] for s in ("1/2", "2/2")]
        names = [{c["name"] for c in checks} for checks in shards]
        self.assertFalse(names[0] & names[1])
        self.assertEqual(len(names[0] | names[1]), 6)
        self.assertEqual(self.report("--type", "A-", ROOT)["passed"], 2)
        self.assertEqual(self.report("--type", "AB+", ROOT)["passed"], 2)
        self.cli("--type", "invalid", ROOT, code=2)
        self.cli("--shard", "1/0", ROOT, code=2)
        self.write("theranos.json", {"panels": [{"name": "cases", "reference": "gold", "targets": [
            {"name": "bad", "run": ["printf", "broken"]}, {"name": "gold", "run": ["printf", "yes"]},
            {"name": "good", "run": ["printf", "yes"]},
        ], "samples": [{"name": "one"}, {"name": "two"}]}]})
        self.cli("--json-file", "prior.json", code=1)
        results = self.report("--rerun-failed", "prior.json", "--shard", "2/2", code=1)["results"]
        self.assertEqual([r["check"]["target"] for r in results], ["gold", "bad"])
        self.assertEqual(results[1]["check"]["reference"], 0)

    @unittest.skipUnless(shutil.which("blood"), "native tag selection needs Blood")
    def test_native_blood_tags(self):
        src = ROOT / "examples/blood"
        shutil.copytree(src, self.cwd / "ledger", ignore=shutil.ignore_patterns(".blood"))
        for tag in ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"):
            [result] = self.report("--type", tag, "ledger")["results"]
            self.assertEqual(result["check"]["run"][-2:], ["-k", f"[{tag}]"])
            self.assertEqual(result["check"]["blood_type"], tag)
            self.assertIn(f".[{tag}] ", result["check"]["blood_test"])
            self.assertEqual(result["attempts"][0]["blood"]["ran"], 1)
        result = self.report("--repeat", "2", "ledger", BLOOD_NO_VERDICT_CACHE="0")
        self.assertEqual((result["passed"], result["planned"]), (8, 1))
        for row in result["results"]:
            self.assertEqual([a["blood"]["cached"] for a in row["attempts"]], [False, False])
        self.assertEqual(self.report("-k", "blank balance", "ledger")["passed"], 1)
        self.assertIn("ledger.", self.cli("blood", "--list", cwd=self.cwd / "ledger").stdout)
        self.assertEqual(self.report("ledger/src/ledger_tests.blood")["passed"], 8)

    @unittest.skipUnless(shutil.which("blood"), "needs Blood")
    def test_blood_per_test_results_replay_and_exact_rerun(self):
        self.write("package.blood", 'Package { name: "account" }')
        source = self.write("src/account_tests.blood", """namespace account
test "fee" { assert false }
test "fee in euros" { assert true }
test "[B-] limit" (seed: u64, mut t: std.Tape) {
    let value = t.uint_span(0, 99)
    assert value < 10
}
test "seeds" (seed: u64) { assert seed <= 7 }
""")
        report = self.report("--json-file", "native.json", "--junit", "suite.xml", "--html", "run.html",
                             "blood", code=1)
        self.assertEqual((report["total"], report["passed"], report["failed"]), (4, 2, 2))
        rows = {r["check"]["blood_test"]: r for r in report["results"]}
        self.assertEqual(rows["account.seeds"]["attempts"][0]["blood"]["ran"], 8)
        self.assertIn("src/account_tests.blood:2", rows["account.fee"]["attempts"][0]["reason"])
        evidence = rows["account.[B-] limit"]["attempts"][0]["blood"]
        self.assertEqual(evidence["engine"], "vm")
        self.assertEqual(evidence["seed"], 0)
        self.assertGreater(evidence["probes"], 0)
        self.assertTrue(evidence["reduced"].endswith("_10"), evidence)
        self.assertIn(evidence["reduced"], (self.cwd / "run.html").read_text())
        root = ET.parse(self.cwd / "suite.xml").getroot()
        self.assertEqual(len(root.findall("testcase")), 4)
        self.assertEqual(len(root.findall("testcase/failure")), 2)
        self.assertIn(evidence["reduced"], "".join(root.itertext()))
        replay = self.report(*shlex.split(evidence["rerun"]), code=1)
        self.assertEqual(replay["failed"], 1)
        self.assertIn("10 >= 10", replay["results"][0]["attempts"][0]["reason"])
        # A report never provides command lines, replay commands or a working directory.
        for row in rows.values():
            row["check"]["run"] = ["touch", "rogue"]
            row["attempts"][0]["blood"]["rerun"] = "touch rogue"
        self.write("native.json", report)
        source.write_text(source.read_text().replace("assert false", "assert true").replace("< 10", "< 100"))
        again = self.report("--rerun-failed", "native.json", "blood")
        self.assertEqual(again["passed"], 2)
        self.assertEqual({r["check"]["blood_test"] for r in again["results"]}, {"account.fee", "account.[B-] limit"})
        self.assertFalse((self.cwd / "rogue").exists())
        selected = self.report("--type", "B-", "--rerun-failed", "native.json")
        self.assertEqual(selected["passed"], 1)
        source.write_text(source.read_text().replace('"fee"', '"gone"'))
        self.cli("--rerun-failed", "native.json", code=1)

    @unittest.skipUnless(shutil.which("blood"), "needs Blood")
    def test_blood_diagnostics_and_mixed_reference_positions(self):
        self.write("lib/package.blood", 'Package { name: "math" }')
        self.write("lib/src/math_tests.blood", """namespace math
test "works" { assert true }
test "refused" { let n: u64 = false; assert n == 2 }
""")
        self.write("theranos.json", {
            "suites": [{"name": "math suite", "framework": "blood", "cwd": "lib"}],
            "panels": [{"name": "match", "reference": "gold", "targets": [
                {"name": "gold", "run": ["printf", "a"]}, {"name": "new", "run": ["printf", "b"]},
            ], "samples": [{"name": "sample"}]}],
        })
        report = self.report(code=1)
        self.assertEqual([r["status"] for r in report["results"]], ["error", "pass", "pass", "fail"])
        self.assertIn("type_mismatch", report["results"][0]["attempts"][0]["reason"])
        self.assertEqual(report["results"][3]["check"]["reference"], 2)
        self.assertIn("no matching tests", self.cli("blood", "-k", "absent", cwd=self.cwd / "lib", code=1).stdout)
        self.write("lib/src/math_tests.blood", "namespace math\ntest \"broken\" { assert }\n")
        self.assertIn("math_tests.blood", self.cli("lib", code=1).stdout)

    @unittest.skipUnless(shutil.which("blood"), "needs Blood")
    def test_blood_vm_replays_an_overflow_before_and_after_fixing_it(self):
        project = self.cwd / "batch"
        shutil.copytree(ROOT / "examples/overflow/blood", project, ignore=shutil.ignore_patterns(".blood"))
        run = self.cli("--github", "--json", "--type", "B+", "blood", "--engine", "vm", "--seed", "0",
                       cwd=project, code=1, GITHUB_WORKSPACE=str(self.cwd))
        row = json.loads(run.stdout)["results"][0]
        evidence = row["attempts"][0]["blood"]
        self.assertTrue(evidence["original"].endswith("_310"))
        self.assertTrue(evidence["reduced"].endswith("_256"))
        self.assertEqual(row["location"], {"file": "batch/src/batch_tests.blood", "line": 5, "column": 0})
        self.assertIn("file=batch/src/batch_tests.blood,line=5", run.stderr)
        replay = shlex.split(evidence["rerun"])
        red = self.cli(*replay, cwd=project, code=1)
        self.assertIn("0 != 256", red.stdout)
        path = project / "src/batch_tests.blood"
        path.write_text(path.read_text().replace("count & 255", "count"))
        self.assertEqual(self.report(*replay, cwd=project)["passed"], 1)
        for args in [("--fuzz", "20"), ("--seeds", "4:20")]:
            [item] = self.report("blood", *args, cwd=project)["results"]
            self.assertEqual(item["attempts"][0]["blood"]["ran"], 20)

    @unittest.skipUnless(shutil.which("blood"), "needs Blood")
    def test_blood_large_protocol_and_native_fail_fast(self):
        self.write("package.blood", 'Package { name: "group" }')
        path = self.write("src/group_tests.blood", "namespace group\n" + "".join(
            f'test "[A+] case {i}" {{ assert true }}\n' for i in range(130)))
        report = self.report("blood")
        self.assertEqual((report["planned"], report["passed"], report["total"]), (1, 130, 130))
        self.assertEqual(len({row["check"]["blood_test"] for row in report["results"]}), 130)
        path.write_text('namespace group\n' + ''.join(
            f'test "red {i}" {{ assert false }}\n' for i in range(6)))
        # The compiler can finish an entire native cohort before stopping.
        fast = self.report("--json-file", "red.json", "blood", "-x", code=1,
                           BLOOD_NO_VERDICT_CACHE="1", BLOOD_TEST_COHORT="0")
        self.assertEqual((fast["failed"], fast["skipped"], fast["passed"]), (1, 5, 0))
        self.assertEqual(len([r for r in fast["results"] if r["status"] == "skipped"]), 5)
        path.write_text(path.read_text().replace("false", "true"))
        self.assertEqual(self.report("--rerun-failed", "red.json", "blood")["passed"], 6)

    def test_blood_does_not_accept_incomplete_or_inconsistent_results(self):
        blood = self.write("bin/blood", '#!/bin/sh\ncat response\n')
        blood.chmod(0o755)
        choice = {"name": "test.x", "observation": {"engine": "vm", "stop": "Complete", "ran": 1}}
        response = {"passed": 1, "executed": 1, "picked": 1, "ok": True, "exit_code": 0, "choices": [choice]}
        env = {"PATH": f"{blood.parent}:{os.environ['PATH']}"}
        self.write("response", response)
        self.assertEqual(self.report("blood", **env)["passed"], 1)
        for bad in [
            "not JSON", '{"ok": true', {**response, "passed": 2}, {**response, "executed": 0},
            {**response, "picked": 2}, {**response, "omitted": 1}, {**response, "exit_code": 1},
            {**response, "choices": [choice, choice]}, {**response, "choices": []},
            {**response, "choices": [{**choice, "observation": {**choice["observation"], "ran": 0}}]},
            {**response, "picked": 2, "choices": [choice, {"name": "test.y", "observation": None}]},
        ]:
            self.write("response", bad)
            result = self.report("blood", **env, code=1)
            self.assertEqual(result["results"][0]["status"], "error")
            self.assertEqual(result["passed"], 0)

    def test_output_escaping_and_ci(self):
        hostile = '<script>alert("no")</script>&\x1b[31m\x01'
        self.write("theranos.json", {"name": "R&D", "suites": [
            {"name": '<team "x">', "run": [sys.executable, "-c", "import sys;print(sys.argv[1]);sys.exit(3)", hostile]},
        ]})
        report = self.report("--html", "report.html", "--junit", "report.xml", code=1)
        self.assertEqual(report["results"][0]["attempts"][0]["stdout"], hostile + "\n")
        markup = (self.cwd / "report.html").read_text()
        self.assertNotIn("<script>alert", markup)
        self.assertIn("&lt;script&gt;", markup)
        root = ET.parse(self.cwd / "report.xml").getroot()
        self.assertEqual(root.attrib["name"], "R&D")
        self.assertEqual(root.attrib["failures"], "1")
        self.assertIsNotNone(root.find("testcase/failure"))
        self.assertNotIn("\x1b", self.cli(code=1).stdout)
        self.cli("--html", "theranos.json", code=2)
        self.cli("--junit", "out", "--html", "./out", code=2)

    def test_github_annotations_point_at_real_source_files(self):
        self.write("test_charge.py", "def test_charge():\n    assert 1 == 4\n")
        self.write("test,fee%.test.ts", "import {it,expect} from 'vitest';\nit('fee',()=>expect(1).toBe(4));\n")
        self.write("charge_test.cpp", "#include <gtest/gtest.h>\nTEST(A, B) { EXPECT_EQ(1,4); }\n")
        result = self.cli("--builtin", "--github", "--json", "--junit", "run.xml",
                          code=1, GITHUB_WORKSPACE=str(self.cwd))
        rows = json.loads(result.stdout)["results"]
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertEqual(row.get("location", {}).get("file"), row["check"]["name"], row)
            self.assertEqual(row["location"]["line"], 2)
        self.assertEqual(len(ET.parse(self.cwd / "run.xml").findall("testcase[@line='2']")), 3)
        self.assertEqual(len(result.stderr.splitlines()), 3)
        self.assertIn("file=test%2Cfee%25.test.ts,line=2,col=", result.stderr)
        self.assertIn("expected 1 to be 4", result.stderr)
        self.assertIn("assertion failed:", result.stderr)
        self.assertIn("AssertionError", result.stderr)
        self.assertNotIn("runner.cjs", result.stderr)
        self.assertNotIn("runner.py", result.stderr)
        self.cli("list", "--github", code=2)

    def test_github_escapes_control_sequences_and_resolves_the_manifest(self):
        panel = {"name": "a,b:c%0A::warning::", "reference": "old", "targets": [
            {"name": "old", "run": ["sh", "-c", "echo 0", "--"]},
            {"name": "new", "run": ["sh", "-c", "echo 1", "--"]}],
            "generate": {"count": 1, "args": [{"min": 0, "max": 1}]},
            "samples": [{"name": "weird, case", "args": ["120"]}]}
        text = json.dumps({"panels": [panel]}, indent=2)
        self.write("theranos.json", text)
        result = self.cli("--json", "--github", code=1, GITHUB_WORKSPACE=str(self.cwd))
        self.assertEqual(len(result.stderr.splitlines()), 2)
        self.assertIn("title=a%2Cb%3Ac%250A%3A%3Awarning%3A%3A", result.stderr)
        self.assertIn("expected \"0\"%0A+ received \"1\"", result.stderr)
        failures = [r for r in json.loads(result.stdout)["results"] if r["status"] == "fail"]
        for r, marker in zip(failures, ("weird, case", '"generate"')):
            expected = next(i + 1 for i, line in enumerate(text.splitlines()) if marker in line)
            self.assertEqual(r["location"]["line"], expected)
            self.assertIn(f"file=theranos.json,line={expected}", result.stderr)
        result = self.cli("--github", "--", "printf", "%s", "::error::rogue\n##[error]also rogue")
        self.assertFalse(any(line.strip().startswith("::") for line in result.stdout.splitlines()))
        self.assertNotIn("##[error]", result.stdout)
        self.assertEqual(result.stderr, "")
        payload = "::error::rogue\n##[warning]bad\n#\\#\r\nend"
        result = self.cli("--json", "--json-file", "real.json", "--", "printf", "%s", payload, GITHUB_ACTIONS="true")
        self.assertNotIn("##[warning]", result.stdout)
        self.assertEqual(json.loads(result.stdout)["results"][0]["attempts"][0]["stdout"], payload)
        self.assertEqual(json.loads(result.stdout), json.loads((self.cwd / "real.json").read_text()))
        self.assertIn("##[warning]", (self.cwd / "real.json").read_text())
        result = self.cli("--github", "--", "sh", "-c", "echo /etc/hosts:7:4; exit 1",
                          code=1, GITHUB_WORKSPACE=str(self.cwd))
        self.assertNotIn("file=", result.stderr)

    def test_github_uses_suite_assertions_and_rejects_invalid_source_locations(self):
        self.write("real file.py", "assert True\n")
        self.write("node_modules/misleading.ts", "throw new Error()\n")
        (self.cwd / "linked.py").symlink_to("/etc/hosts")
        (self.cwd / "folder").symlink_to("/etc", target_is_directory=True)
        output = "\n".join([
            "real file.py:0:5", "real file.py:-1:1", "real file.py:88888888888888888",
            "real file.py:1broken", "real file.py:7:2invalid", 'File "real file.py", line 3abc',
            "linked.py:1", "folder/hosts:1", "node_modules/misleading.ts:1", "/etc/hosts:1",
            "file:///unknown%00.ts:1:3", "at src/unknown.ts:400:23", "##[error]rogue",
        ])
        manifest = json.dumps({"suites": [
            {"run": ["printf", "actual"], "expect": {"stdout": "expected"}},
            {"name": "unlocated", "run": ["sh", "-c", 'printf "%s" "$1"; exit 1', "sh", output]},
            {"name": "located", "run": ["sh", "-c", 'echo "$1"; exit 1', "sh",
                                        f"at x ({(self.cwd / 'real file.py').as_uri()}:1:3)"]},
        ]}, indent=2)
        self.write("theranos.json", manifest)
        result = self.cli("--github", "--json", code=1, GITHUB_WORKSPACE=str(self.cwd))
        one, two, three = json.loads(result.stdout)["results"]
        line = next(i for i, s in enumerate(manifest.splitlines(), 1) if '"expect"' in s)
        self.assertEqual(one["location"], {"file": "theranos.json", "line": line, "column": 0})
        self.assertNotIn("location", two)
        self.assertEqual(three["location"], {"file": "real file.py", "line": 1, "column": 3})
        self.assertEqual(len(result.stderr.splitlines()), 3)
        self.assertNotIn("##[error]", result.stderr + result.stdout)

    @unittest.skipUnless(shutil.which("blood"), "needs Blood")
    def test_native_annotation_from_a_subdirectory(self):
        self.write("lib/package.blood", 'Package { name: "tax" }')
        self.write("lib/src/tax_tests.blood", 'namespace tax\ntest "tax fails" {\n    assert false\n}\n')
        p = self.cli("--github", "lib", code=1, GITHUB_WORKSPACE=str(self.cwd))
        self.assertIn("::error title=tax.tax fails,file=lib/src/tax_tests.blood,line=3::", p.stderr)
        self.assertIn("Replay: cd lib", p.stderr)

    def test_report_destinations_checked_before_the_first_child(self):
        source = self.write("test.sh", "touch ran\n")
        (self.cwd / "link").symlink_to(source)
        executable = self.write("external", "#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        self.write("index.html", "<!doctype html><p>Welcome!</p>")
        self.write("pom.xml", "<project/>")
        self.write("private.json", {"precious": True})
        for filename in ["test.sh", "link", "external", "index.html", "pom.xml", "private.json"]:
            self.cli("--html", filename, code=2)
        (self.cwd / "pom.xml").unlink()
        self.cli("--html", "report", "--junit", "report/tests.xml", code=2)
        self.assertFalse((self.cwd / "ran").exists())
        self.assertEqual(source.read_text(), "touch ran\n")
        self.cli("--html", "nested/ci/report.html", "--junit", "nested/results.xml")
        self.assertTrue((self.cwd / "nested/ci/report.html").is_file())
        self.assertTrue((self.cwd / "nested/results.xml").is_file())
        for _ in range(2):
            self.cli("--html", "nested/ci/report.html", "--junit", "nested/results.xml", "--json-file", "latest.json")

    def test_polyglot_ledger_builds_once_per_available_compiler(self):
        tools = {"Python": "python3", "JavaScript": "node", "Ruby": "ruby", "Blood": "blood",
                 "C": "cc", "C++": "c++", "Go": "go", "Rust": "rustc", "Swift": "swiftc"}
        panel = json.loads((ROOT / "examples/ledger/theranos.json").read_text())["panels"][0]
        self.assertEqual([target["name"] for target in panel["targets"]], list(tools))
        panel["targets"] = [t for t in panel["targets"] if shutil.which(tools[t["name"]])]
        shutil.copytree(ROOT / "examples/ledger", self.cwd / "ledger", ignore=shutil.ignore_patterns(".blood"))
        self.write("ledger/theranos.json", {"panels": [panel]})
        result = self.report("ledger")
        self.assertEqual(result["passed"], len(panel["targets"]) * len(panel["samples"]))
        self.assertTrue(all(not row["build_ms"] for row in result["results"][len(panel["targets"]):]))

    def test_reference_mismatches_and_missing_reference(self):
        spec = {"panels": [{"name": "parity", "reference": "first", "targets": [
            {"name": "second", "run": ["printf", "no"]},
            {"name": "first", "run": ["printf", "yes"]},
        ], "samples": [{"name": "case"}]}]}
        self.write("theranos.json", spec)
        results = self.report("-k", "second", code=1)["results"]
        self.assertEqual([r["status"] for r in results], ["pass", "fail"])
        self.assertIn("vs first", results[1]["attempts"][0]["reason"])
        spec["panels"][0]["targets"][1]["run"] = ["missing-theranos-reference"]
        self.write("theranos.json", spec)
        self.assertEqual(self.report(code=1)["results"][1]["status"], "blocked")

    def test_generated_samples_are_repeatable_and_whole_across_shards(self):
        source = ROOT / "examples/overflow"
        plan = self.report("list", source)["checks"]
        self.assertEqual(len(plan), 18)
        self.assertEqual(plan, self.report("list", "-j", "1", source)["checks"])
        parts = [self.report("list", "--shard", f"{i}/2", source)["checks"] for i in (1, 2)]
        seeds = set()
        for part in parts:
            for i in range(0, len(part), 2):
                left, right = part[i:i+2]
                self.assertEqual(left["sample_args"], right["sample_args"])
                if "seed" in left:
                    self.assertNotIn(left["seed"], seeds)
                    self.assertEqual(right["reference"], i)
                    seeds.add(left["seed"])
        self.assertEqual(seeds, set(range(42, 50)))
        [a, b] = self.report("list", "--seed", "44", "--cases", "1", "--type", "AB+", source)["checks"]
        self.assertEqual(a["sample_args"], plan[6]["sample_args"])
        self.assertEqual(b["seed"], 44)
        self.assertEqual(b["name"], "seed 44")
        self.cli("--cases", "0", source, code=2)
        self.cli("--seed", str(2**64 - 1), source, code=2)
        self.cli("--seed", "1", ROOT, code=2)

    def test_reduced_counterexample_replays_after_a_fix(self):
        source = ROOT / "examples/overflow/theranos.json"
        spec = json.loads(source.read_text())
        panel = spec["panels"][0]
        panel["name"] = "Don't $(touch unexpected)"
        path = self.write("a manifest.json", spec)
        result = self.report("--shrink", "--json-file", "run.json", "--junit", "suite.xml",
                             "--html", "report.html", path.name, code=1)
        [row] = [r for r in result["results"] if "counterexample" in r]
        witness = row["counterexample"]
        self.assertEqual(witness["sample"]["args"], ["256"])
        self.assertIn('expected "256"', witness["difference"])
        self.assertIn('received "0"', witness["difference"])
        self.assertLessEqual(len(witness["trials"]), 64)
        self.assertEqual({t["outcome"] for t in witness["trials"]}, {"agree", "differ"})
        for file in ["suite.xml", "report.html"]:
            self.assertIn("--replay", (self.cwd / file).read_text())
        program, *args = shlex.split(witness["replay"])
        self.assertEqual(program, "theranos")
        pair = self.report(*args, code=1)
        self.assertEqual((pair["total"], pair["failed"]), (2, 1))
        self.assertEqual(pair["results"][1]["check"]["sample_args"], ["256"])
        self.assertFalse((self.cwd / "unexpected").exists())
        panel["samples"].append(witness["sample"])
        panel["targets"][1]["run"][2] = "console.log(Number(process.argv[1]))"
        self.write(path.name, spec)
        self.assertEqual(self.report(*args)["passed"], 2)
        self.assertEqual(self.report("--shrink", path.name)["passed"], 20)
        self.assertEqual(self.report("--rerun-failed", "run.json", path.name)["passed"], result["failed"] * 2)
        token = json.loads(args[args.index("--replay") + 1])
        for update in [{"args": []}, {"args": ["1025"]}, {"args": ["--help"]}, {"args": ["+2"]},
                       {"sample": "Small batch"}, {"target": "Python"}, {"run": ["touch", "unexpected"]}]:
            self.cli("--replay", json.dumps({**token, **update}), path.name, code=2)
        self.assertFalse((self.cwd / "unexpected").exists())

    def test_shrink_compiled_program_never_accepts_a_crash_as_evidence(self):
        self.write("port.c", """#include <stdio.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    if (argc != 4 || atoi(argv[1]) != 13) return 3;
    int x = atoi(argv[2]);
    if (!x) return 4;
    printf("%d\\n", x < -16 ? 1 : 0);
    return 0;
}""")
        self.write("theranos.json", {"panels": [{
            "name": "ports", "reference": "old",
            "targets": [{"name": "old", "run": ["sh", "-c", "echo 0", "--"]},
                        {"name": "new", "framework": "c", "args": ["port.c", "--", "13"]}],
            "samples": [{"name": "edge", "args": ["-980", "9"]}]}]})
        result = self.report("--shrink", "-j", "1", code=1)
        witness = result["results"][1]["counterexample"]
        self.assertEqual(witness["sample"]["args"], ["-17", "0"])
        self.assertIn("invalid", [t["outcome"] for t in witness["trials"]])
        replay = self.report(*shlex.split(witness["replay"])[1:], code=1)
        self.assertEqual(replay["results"][1]["check"]["binary_args"], ["13", "-17", "0"])

    def test_shrink_rejects_an_unfinished_suite_even_with_identical_output(self):
        # Match the harness's original stdout exactly, but exit before its
        # assertion runs on the first confirmation probe.
        self.write("check.c", """#include <theranos.h>
TEST(amount) {
    FILE *once = fopen("started", "wx");
    if (!once) { puts("PASS amount"); exit(0); }
    fclose(once);
    CHECK(1);
}
""")
        self.write("theranos.json", {"panels": [{
            "name": "checks", "reference": "reference",
            "targets": [{"name": "reference", "run": ["sh", "-c", "echo different", "--"]},
                        {"name": "test", "framework": "c", "args": ["check.c"]}],
            "samples": [{"name": "count", "args": ["20"]}]}]})
        row = self.report("--builtin", "--shrink", code=1)["results"][1]
        self.assertEqual(row["attempts"][0]["stdout"], "PASS amount\n")
        self.assertNotIn("counterexample", row)
        self.assertIn("Could not reproduce", row["attempts"][0]["reason"])

    def test_shrink_unstable_disagreement_and_generator_errors(self):
        panel = {"name": "ports", "reference": "a", "targets": [
            {"name": "a", "run": ["sh", "-c", "echo 0", "--"]},
            {"name": "b", "run": ["sh", "-c", "if test -e ran; then echo 0; else touch ran; echo 1; fi", "--"]}],
            "samples": [{"name": "edge", "args": ["98"]}]}
        for bad in [
            {"args": []}, {"count": 0, "args": [{"min": -1, "max": 3}]},
            {"args": [{"min": 4, "max": -4}]}, {"args": [{"min": 0, "max": 2**63}]},
            {"args": [{"min": 0, "max": 1, "typo": False}]},
        ]:
            self.write("theranos.json", {"panels": [{**panel, "generate": bad}]})
            self.cli(code=2)
        self.write("theranos.json", {"panels": [panel]})
        self.cli("--shrink", "--input", "-", stdin="hello", code=2)
        self.assertFalse((self.cwd / "ran").exists())
        record = self.report("--shrink", code=1)["results"][1]
        self.assertNotIn("counterexample", record)
        self.assertIn("Could not reproduce", record["attempts"][0]["reason"])
        # The first differing line stays identical; the second one changes.
        # A truncated summary cannot be used to confirm a stable witness.
        panel["targets"][1]["run"] = [
            "sh", "-c", "echo 1; if test -e again; then echo b; else touch again; echo a; fi", "--"]
        self.write("theranos.json", {"panels": [panel]})
        record = self.report("--shrink", code=1)["results"][1]
        self.assertNotIn("counterexample", record)
        self.assertIn("Could not reproduce", record["attempts"][0]["reason"])

    def test_large_logs_compared_before_truncation(self):
        huge = "λ" * 45000
        self.write("theranos.json", {"panels": [{"name": "large", "targets": [
            {"run": [sys.executable, "-c", "print('λ' * 45000)"]},
        ], "samples": [{"name": "case", "stdout": huge}]}]})
        attempt = self.report()["results"][0]["attempts"][0]
        self.assertTrue(attempt["truncated"])
        self.assertNotIn("�", attempt["stdout"])

    def test_compatibility_without_node_modules_or_pytest(self):
        result = self.report("--builtin", FILES / "test_ledger.py", FILES / "ledger.test.ts")
        self.assertEqual(result["passed"], 2)
        self.assertTrue(all(r["check"]["engine"] == "builtin" for r in result["results"]))
        self.write("wrong.test.js", """
          const {describe, beforeEach, test, expect} = require('@jest/globals');
          describe('math', () => {
            let n = 0;
            beforeEach(() => {n = 2});
            test.each([[2,4],[1,99]])('%i', (x,y) => expect(x+n).toBe(y));
          });
        """)
        self.write("test_bad.py", "def test_bad(): assert 2 + 2 == 5\n")
        result = self.report("--builtin", "wrong.test.js", "test_bad.py", code=1)
        self.assertEqual(result["failed"], 2)
        self.assertIn("99", result["results"][0]["attempts"][0]["stdout"])
        self.assertIn("AssertionError", result["results"][1]["attempts"][0]["stderr"])
        self.assertFalse((self.cwd / "node_modules").exists())

    def test_empty_or_unsupported_compatibility_features_fail(self):
        self.write("test_empty.py", "x = 1")
        self.write("test_bad.py", "def test_x(missing_fixture): pass")
        self.write("empty.test.js", "const x = 1;")
        self.write("bad.test.js", "test('x', () => expect(true).toMatchSnapshot());")
        for file, runner in [("test_empty.py", "pytest"), ("test_bad.py", "pytest"),
                             ("empty.test.js", "jest"), ("bad.test.js", "jest")]:
            self.cli("--builtin", runner, file, code=1)
        self.write("valid.test.js", """
            test('reject', async () => {
              const f = jest.fn().mockRejectedValueOnce(Error('oops')).mockResolvedValue(42);
              await expect(f()).rejects.toThrow('oops');
              await expect(f()).resolves.not.toBe(41);
            });
        """)
        self.cli("--builtin", "jest", "valid.test.js")
        self.cli("--builtin", "jest", "valid.test.js", "empty.test.js", code=1)

    def test_early_successful_exit_cannot_pass_a_partial_suite(self):
        self.write("test_exit.py", "import os\ndef test_exit(): os._exit(0)\ndef test_later(): assert False")
        self.write("quit.test.js", "test('exit', () => process.exit(0)); test('later', () => expect(1).toBe(2));")
        self.write("quit.test.c", "#include <theranos.h>\nTEST(quit) { exit(0); }\nTEST(later) { CHECK(0); }")
        self.write("quit_test.cpp", "#include <gtest/gtest.h>\nTEST(Suite, Quit) { _Exit(0); }")
        run = self.report("--builtin", "test_exit.py", "quit.test.js", "quit.test.c", "quit_test.cpp", code=1)
        self.assertEqual(run["failed"], 4)
        for result in run["results"]:
            [attempt] = result["attempts"]
            self.assertEqual((result["status"], attempt["exit"]), ("error", 0))
            self.assertIn("before completing", attempt["reason"])

    def test_each_builtin_attempt_must_finish_independently(self):
        self.write("test_repeat.py", """
import os
from pathlib import Path
def test_repeat():
    if Path("first").exists(): os._exit(0)
    Path("first").touch()
""")
        self.write("other.test.js", "test('independent', () => expect(2 + 2).toBe(4))")
        run = self.report("--builtin", "--repeat", "3", "test_repeat.py", "other.test.js", code=1)
        self.assertEqual((run["passed"], run["failed"], run["flaky"]), (1, 1, 1))
        py, js = run["results"]
        self.assertEqual([a["status"] for a in py["attempts"]], ["pass", "error", "error"])
        self.assertEqual([a["status"] for a in js["attempts"]], ["pass"] * 3)
        self.cli("--builtin", "pytest", "--help")

    def test_parallel_builtin_checks_share_a_binary_but_never_a_completion_file(self):
        self.write("shared.c", "#include <theranos.h>\nTEST(ok) { CHECK(1); }")
        self.write("theranos.json", {"panels": [{
            "name": "workers", "reference": "a",
            "targets": [{"name": n, "framework": "c", "args": ["shared.c"]} for n in "ab"],
            "samples": [{"name": str(i)} for i in range(8)]}]})
        result = self.report("--builtin", "-j", "4", "--repeat", "3")
        self.assertEqual(result["passed"], 16)
        self.assertEqual(sum(row["build_ms"] > 0 for row in result["results"]), 1)
        for row in result["results"]:
            self.assertEqual([a["stdout"] for a in row["attempts"]], ["PASS ok\n"] * 3)

    def test_js_selection_hooks_and_spies_without_a_project(self):
        self.write("ledger.test.ts", """
            import { describe, test, expect, vi } from 'vitest';
            const service = {charge(value: number) { return value + 2; }};
            describe('ledger', () => {
              test('charge saved', () => {
                const spy = vi.spyOn(service,'charge').mockReturnValueOnce(10);
                expect(service.charge(0)).toBe(10);
                expect(service.charge(2)).toBe(4);
                expect(spy).toHaveBeenNthCalledWith(1,0);
                expect(spy).toHaveBeenLastCalledWith(2);
                expect({meta:{id:1},ok:true}).toMatchObject({meta:{id:1}});
                spy.mockRestore();
                expect(service.charge(1)).toBe(3);
              });
              test('wrong', () => expect({ok:false}).toMatchObject({ok:true}));
            });
        """)
        self.write("other_test.js", 'test("ignored", () => {throw Error("wrong suite")})')
        self.cli("--builtin", "vitest", "-t", "^ledger charge")
        self.cli("--builtin", "vitest", "--testNamePattern=wrong", code=1)
        self.cli("--builtin", "vitest", "-t", "^nothing$", code=1)
        self.cli("--builtin", "jest", "--runInBand", "other_test.js", code=1)
        self.write("test.js", """
            const { strictEqual } = require('node:assert');
            describe('group', () => {
              let total;
              beforeEach(done => { total = 10; done(); });
              it('ok', done => { strictEqual(total,10); done(); });
              it('no', () => { throw Error('bad') });
            });
        """)
        self.cli("--builtin", "mocha", "--grep", "group ok", "test.js")
        self.cli("--builtin", "mocha", "--grep", "group no", "test.js", code=1)

    def test_mocha_quoted_globs_keep_helpers_out_of_collection(self):
        self.write("test/check.js", "module.exports = require('node:assert/strict')")
        self.write("test/amount-test.js", "it('one', () => require('./check')(true))")
        self.write("test/more/amount-test.js", "it('two', () => require('../check')(true))")
        self.write("test/broken.js", "throw Error('not a test file')")
        self.write("test/vendor/ignored-test.js", "throw Error('dependency')")
        pattern = "test/**/*-test.js"
        run = self.report("--builtin", "mocha", pattern, "test/amount-test.js")
        log = run["results"][0]["attempts"][0]["stdout"]
        self.assertRegex(log, r"\bpass 2\b")
        self.cli("--builtin", "mocha", pattern, "missing/**/*.js", code=1)
        self.write("test/more/amount-test.js", "it('two', () => require('../check')(false))")
        self.cli("--builtin", "mocha", pattern, code=1)

    def test_builtin_imports_commonjs_helpers_without_loading_an_installed_framework(self):
        self.write("node_modules/@jest/globals/index.js", "throw Error('used the installed framework')")
        self.write("amount.json", '{"amount": 42}')
        self.write("helper.cjs", """
const {test, expect} = require('@jest/globals');
module.exports = () => test('from CJS', () => expect(require('./amount.json').amount).toBe(42));
""")
        self.write("one.test.mjs", "import register from './helper.cjs'; register();")
        self.write("two.test.cts", """
const {test, expect} = require('@jest/globals');
const cents: number = 42;
test('from CTS', () => expect(cents).toBe(42));
""")
        run = self.report("--builtin", "jest", "one.test.mjs", "two.test.cts")
        self.assertRegex(run["results"][0]["attempts"][0]["stdout"], r"\bpass 2\b")
        self.write("amount.json", '{"amount": 41}')
        self.cli("--builtin", "jest", "one.test.mjs", code=1)

    def test_ts_imports_async_loading_globals_and_nested_matchers(self):
        self.write("package.json", {"type": "module"})
        self.write("lib/index.ts", "export const id: number = 42;")
        self.write("source.ts", "export { id } from './lib';")
        self.write("test-worker.mjs", "throw Error('not a Vitest file');")
        self.write("stage.ts", "await new Promise(r=>setTimeout(r,25)); globalThis.loaded = true;")
        self.write("src.test.ts", """
import {it, expect, vi, afterEach, describe} from 'vitest';
import {id} from './source.js';
import {id as other} from './source';
afterEach(() => vi.unstubAllGlobals());
describe.skipIf(true)('ignored', () => it('never', () => { throw Error() }));
it('checks async work', async () => {
  vi.stubGlobal('loaded', false);
  void import('./stage');
  await vi.dynamicImportSettled();
  expect(globalThis.loaded).toBe(true);
  expect(id).toBe(other);
  expect(42n).toBeGreaterThan(40);
  expect({meta:[id]}).toHaveProperty('meta[0]',42);
  expect(import.meta.env.MODE).toBe('test');
  expect(import.meta.env.DEV).toBe(process.env.NODE_ENV !== 'production');
  expect({a:1,b:undefined}).toEqual({a:1});
  expect({a:1,b:undefined}).not.toStrictEqual({a:1});
  const fn = vi.fn();
  vi.mocked(fn)({id, meta: { person: 'Ada' }});
  expect(fn).toHaveBeenCalledOnce();
  expect(fn).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({id:42}));
  expect(fn.mock.calls).toContainEqual([{id:expect.any(Number),meta:{person:expect.stringMatching(/^A/)}}]);
  expect([1,2,'xyz']).toEqual(expect.arrayContaining([expect.stringContaining('y')]));
});
it.runIf(true)('restores globals', () => expect('loaded' in globalThis).toBe(false));
""")
        self.cli("--builtin", "vitest", "run", "--no-isolate")
        for assertion in [
            "expect(1,'wrong sum').toBe(2)",
            "expect(1,'wrong negation').not.toBe(1)",
            "expect({a:1}).toEqual(expect.objectContaining({a:2}))",
            "expect({a:[1]}).toMatchObject({a:[expect.any(String)]})",
            "expect([{a:true}]).toContainEqual(expect.objectContaining({a:false}))",
            "expect('x').toEqual(expect.not.stringContaining('x'))",
            "expect(vi.fn()).toHaveBeenCalledExactlyOnceWith(42)",
            "expect('12').toBeGreaterThan(11)",
            "expect(undefined).toMatch(/undef/)",
            "expect(3).not.toHaveLength(1)",
            "expect.hasAssertions()",
            "{ expect.assertions(2); expect(42).toBe(42) }",
        ]:
            self.write("bad.test.js", f"test('fails', () => {assertion});")
            self.cli("--builtin", "vitest", "bad.test.js", code=1)
        self.write("bad.test.jsx", "test('skipped by accident', () => {throw Error()})")
        self.assertIn("JSX", self.cli("--builtin", "vitest", code=1).stdout)

    def test_builtin_mock_results_and_async_assertion_counts(self):
        self.write("calls.test.mjs", """
import {it, expect, vi} from 'vitest';
it('retains results until cleared', async () => {
  expect.assertions(8);
  const api = {pay: vi.fn(v => v + 1)};
  api.pay.mockImplementationOnce(() => { throw Error('late'); });
  expect(() => api.pay(1)).toThrow('late');
  expect(api.pay(2)).toBe(3);
  expect(api.pay.mock.results.map(r => r.type)).toEqual(['throw', 'return']);
  expect(api.pay.mock.lastCall).toEqual([2]);
  expect(api.pay.mock.contexts[1]).toBe(api);
  vi.clearAllMocks();
  expect(api.pay.mock.results).toHaveLength(0);
  api.pay.mockResolvedValue(9);
  await expect(api.pay(1)).resolves.toBe(9);
  vi.resetAllMocks();
  expect(api.pay(1)).toBe(2);
});
it('starts the next test at zero', () => expect.assertions(0));
""")
        self.cli("--builtin", "vitest")

    def test_python_fixtures_cleanup_and_selection(self):
        self.write("test_math.py", r"""
import os, sys, pytest

class Account:
    balance = 3

@pytest.mark.parametrize("value", [2,3])
class TestLedger:
    def test_charge(self, value, monkeypatch, capsys, tmp_path):
        assert Account.balance == 3 and 'TH_TEST_X' not in os.environ
        monkeypatch.setattr(Account, 'balance', 42)
        monkeypatch.setenv('TH_TEST_X','3')
        monkeypatch.chdir(tmp_path)
        print(Account.balance + value)
        print(os.environ['TH_TEST_X'], file=sys.stderr)
        captured = capsys.readouterr()
        assert captured.out == str(42 + value)+'\n' and captured.err == '3\n'
        assert capsys.readouterr().out == ''

@pytest.mark.skip(reason='offline')
class TestNetwork:
    def test_endpoint(self):
        assert False

def test_restored():
    assert Account.balance == 3 and 'TH_TEST_X' not in os.environ

def test_unwanted():
    assert False
""")
        result = self.report("--builtin", "pytest", "-v", "-k", "(charge or restored or network) and not unwanted")
        log = result["results"][0]["attempts"][0]["stdout"]
        self.assertEqual(log.count("PASS"), 3)
        self.assertIn("SKIP", log)
        quiet = self.report("--builtin", "pytest", "-q", "-k", "charge or restored")
        self.assertEqual(quiet["results"][0]["attempts"][0]["stdout"].strip(),
                         "3 passed, 0 failed, 0 skipped, 0 xfailed, 0 xpassed")
        self.cli("--builtin", "pytest", "-k", "(unwanted or nonexistent)", code=1)
        self.cli("--builtin", "pytest", "-k", "charge or", code=1)
        self.cli("--builtin", "pytest", "test_math.py::TestLedger::test_charge")

    def test_pytest_from_path_uses_its_own_interpreter(self):
        wrapper = self.write("tools/pytest", '#!/bin/sh\nprintf "local runner: %s" "$1"\n')
        wrapper.chmod(0o755)
        result = self.report("pytest", "-q", PATH=f"{wrapper.parent}:{os.environ['PATH']}")
        row = result["results"][0]
        self.assertEqual(row["check"]["engine"], "native")
        self.assertEqual(row["attempts"][0]["stdout"], "local runner: -q")

    def test_pytest_class_fixtures_ids_and_yield_failure_propagation(self):
        self.write("test_scoped.py", """
import pytest

class TestLedger:
    @pytest.fixture(autouse=True)
    def reset(self):
        self.value = 0
        yield
        assert self.value == 1

    @pytest.fixture
    def charge(self):
        self.value += 1

    @pytest.mark.usefixtures("charge")
    @pytest.mark.parametrize("amount", [1,2], ids=["exact", "wrong"])
    def test_charge(self, amount, capsys):
        print(self.value)
        out,err = capsys.readouterr()
        assert not err and int(out) == amount
""")
        self.cli("--builtin", "pytest", "-k", "exact")
        self.cli("--builtin", "pytest", "test_scoped.py::TestLedger::test_charge[wrong]", code=1)
        for body in [
            "@pytest.mark.parametrize('amount',[1])\ndef test_red(): assert True",
            "class TestRed:\n @pytest.fixture(autouse=True)\n def fx(self): assert False\n def test_red(self): pass",
            "@pytest.fixture\ndef fx():\n try: yield 1\n except AssertionError: pass\ndef test_red(fx): assert False",
            "@pytest.fixture\ndef fx():\n yield 1\n assert False\ndef test_red(fx): assert fx == 1",
            "@pytest.fixture\ndef fx():\n yield 1\n yield 2\ndef test_red(fx): pass",
            "pytest_plugins = ['some_plugin']\ndef test_red(): pass",
        ]:
            self.write("test_red.py", "import pytest\n" + body)
            self.cli("--builtin", "pytest", "test_red.py", code=1)

    def test_pytest_parameter_marks_exception_info_and_totals(self):
        self.write("test_rows.py", r"""
import pytest

@pytest.mark.parametrize("value, expected", [
    pytest.param("42", 42, id="answer"),
    pytest.param("?", 2, id="quarantined", marks=pytest.mark.skip(reason="offline")),
    pytest.param("?", 3, marks=pytest.mark.xfail(raises=ValueError, strict=True)),
    pytest.param("4", 4, marks=[pytest.mark.skipif(False, reason="ok"), pytest.mark.xfail()]),
])
def test_parse(value, expected):
    assert int(value) == expected

@pytest.mark.parametrize("value", [pytest.param((1, 2), id="one tuple")])
def test_pair(value):
    assert value == (1, 2)

@pytest.mark.xfail(False, reason="fixed")
def test_bad_input():
    global recorded
    recorded = True
    bad = pytest.raises(ValueError, match="invalid")
    with bad as error:
        raise ValueError("invalid\nbalance")
    with bad as second:
        raise ValueError("invalid\ncurrency")
    assert error.exconly() == "ValueError: invalid\nbalance"
    assert second.exconly() == "ValueError: invalid\ncurrency"
    assert error.match("balance$") and error.type is ValueError
    assert error.value.args == ("invalid\nbalance",)
""")
        run = self.report("--builtin", "pytest")
        log = run["results"][0]["attempts"][0]["stdout"]
        self.assertIn("3 passed, 0 failed, 1 skipped, 1 xfailed, 1 xpassed", log)
        self.assertIn("SKIP test_rows.py::test_parse[quarantined]", log)
        selected = self.cli("--builtin", "pytest", "test_rows.py::test_parse[answer]").stdout
        self.assertIn("1 passed, 0 failed, 0 skipped", selected)
        self.assertNotIn("quarantined", selected)

    def test_pytest_expected_failure_never_hides_broken_fixtures_or_wrong_error(self):
        for body in [
            "@pytest.mark.xfail(strict=True)\ndef test_bad(): pass",
            "@pytest.mark.xfail(raises=ValueError)\ndef test_bad(): raise TypeError('unrelated')",
            "@pytest.mark.xfail(True)\ndef test_bad(): assert False",
            "@pytest.mark.xfail(False, reason='fixed')\ndef test_bad(): assert False",
            "@pytest.mark.xfail\ndef test_bad(unavailable): assert False",
            "@pytest.fixture\ndef fx():\n yield 1\n assert False\n@pytest.mark.xfail\ndef test_bad(fx): assert False",
            "@pytest.mark.parametrize('n',[pytest.param(1,2)])\ndef test_bad(n): pass",
            "@pytest.mark.parametrize('n',[pytest.param(1, marks=lambda x:x)])\ndef test_bad(n): pass",
            "def test_bad():\n with pytest.raises(Exception): pytest.fail('must propagate')",
            "def test_bad():\n with pytest.raises(ValueError) as e: raise ValueError('wrong')\n e.match('ok')",
            "def test_bad(): raise SystemExit(0)\ndef test_ok(): pass",
            "@pytest.fixture\ndef fx():\n yield\n pytest.skip('late')\ndef test_bad(fx): assert False\ndef test_ok(): pass",
            "def teardown_function(): pytest.xfail('late')\ndef test_bad(): assert False",
        ]:
            with self.subTest(body=body):
                self.write("test_red.py", "import pytest\n" + body)
                self.cli("--builtin", "pytest", "test_red.py", code=1)

    def test_pytest_method_lifecycle_and_attribute_restoration(self):
        self.write("test_hooks.py", """
import pytest

class Account:
    amount = 100

events = []
class TestAccount:
    def setup_method(self, method):
        self.current = method.__name__
        events.append("setup")
    def teardown_method(self):
        assert Account.amount == 100
        events.append("down")
    @pytest.mark.parametrize("i", [0,1])
    def test_charge(self, i, monkeypatch):
        assert self.current == "test_charge" and Account.amount == 100
        monkeypatch.delattr(Account, "amount")
        monkeypatch.delattr(Account, "amount", raising=False)
        assert not hasattr(Account, "amount")
        events.append(i)

def test_order():
    assert events == ["setup", 0, "down", "setup", 1, "down"]
""")
        self.cli("--builtin", "pytest", "test_hooks.py")
        self.write("test_error.py", """
class TestError:
    def teardown_method(self, method):
        raise ValueError(method.__name__)
    def test_first(self): pass
""")
        self.assertIn("ValueError: test_first", self.cli("--builtin", "pytest", "test_error.py", code=1).stdout)

    def test_pytest_class_and_static_methods_are_collected_with_their_marks(self):
        self.write("test_methods.py", """
import pytest
class TestChecks:
    @classmethod
    def test_red(cls):
        assert False, "must run"
    @pytest.mark.parametrize("n", [1, 2])
    @classmethod
    def test_class(cls, n):
        assert cls is TestChecks and n > 0
    @staticmethod
    @pytest.mark.parametrize("n", [3, 4])
    def test_static(n):
        assert n >= 3
    @pytest.mark.skip
    @classmethod
    def test_skipped(cls):
        assert False
    @pytest.mark.xfail(strict=True)
    @staticmethod
    def test_expected():
        assert False
def test_plain(): pass
""")
        [row] = self.report("--builtin", "pytest", code=1)["results"]
        [attempt] = row["attempts"]
        self.assertIn("FAIL test_methods.py::TestChecks::test_red", attempt["stderr"])
        self.assertIn("5 passed, 1 failed, 1 skipped, 1 xfailed, 0 xpassed", attempt["stdout"])
        self.cli("--builtin", "pytest", "test_methods.py::TestChecks::test_class[2]")

    def test_pytest_empty_parameters_and_duplicate_ids_stay_visible_and_selectable(self):
        self.write("test_ids.py", """
import pytest
@pytest.mark.parametrize("value,", [(1,), (2,), (3,)], ids=["row", "row0", "row"])
def test_values(value):
    assert value != 3
@pytest.mark.parametrize("n", [1, 1])
def test_duplicate(n):
    assert n == 1
@pytest.mark.parametrize("item", [])
def test_empty(item):
    assert False
""")
        [row] = self.report("--builtin", "pytest", code=1)["results"]
        [attempt] = row["attempts"]
        self.assertIn("FAIL test_ids.py::test_values[row2]", attempt["stderr"])
        self.assertIn("PASS test_ids.py::test_duplicate[1_0]", attempt["stdout"])
        self.assertIn("SKIP test_ids.py::test_empty[NOTSET]", attempt["stdout"])
        self.assertIn("4 passed, 1 failed, 1 skipped", attempt["stdout"])
        self.cli("--builtin", "pytest", "test_ids.py::test_values[row1]")
        self.cli("--builtin", "pytest", "test_ids.py::test_values[row2]", code=1)

    def test_pytest_parameter_ids_match_native_selectors(self):
        self.write("test_ids.py", r'''
import enum, pytest, re
class State(enum.Enum):
    OPEN = 1
def helper(): pass
@pytest.mark.parametrize("v", [
    "2.4", b"2.4", "\t\n\rΩ🩸\\", b"\t\xff\\", helper, ValueError,
    re.compile(r"\d+"), State.OPEN, 1+2j, {"value": 1},
    pytest.param(17, id="line\nbreak"),
])
def test_item(v): assert v != b"2.4"
@pytest.mark.parametrize("x", [0, 1, 2], ids=[None, "one\t", b"two"])
def test_names(x): pass
@pytest.mark.parametrize("x", [0, 1], ids=lambda x: None if not x else "café")
def test_callable(x): pass
@pytest.mark.parametrize("left", [1, 2])
class TestGrid:
    @pytest.mark.parametrize("right", [3, 4])
    def test_cells(self, left, right): pass
''')
        [row] = self.report("--builtin", "pytest", code=1)["results"]
        [attempt] = row["attempts"]
        self.assertIn("FAIL test_ids.py::test_item[2.4_1]", attempt["stderr"])
        names = {
            "test_item": ["2.4_0", "\\t\\n\\r\\u03a9\\U0001fa78\\\\", "\\t\\xff\\",
                          "helper", "ValueError", r"\\d+", "State.OPEN", "(1+2j)", "v9", r"line\nbreak"],
            "test_names": ["0", r"one\t", "two"],
            "test_callable": ["0", r"caf\xe9"],
            "TestGrid::test_cells": ["3-1", "3-2", "4-1", "4-2"],
        }
        lines = [f"PASS test_ids.py::{name}[{label}]" for name, labels in names.items() for label in labels]
        self.assertEqual(attempt["stdout"].splitlines()[:-1], lines)
        self.cli("--builtin", "pytest", r"test_ids.py::test_item[line\nbreak]")
        self.cli("--builtin", "pytest", "test_ids.py::TestGrid::test_cells[4-2]")
        self.cli("--builtin", "pytest", "test_ids.py::test_item[2.4_1]", code=1)

    def test_pytest_parameter_id_lists_validate_lengths_and_iterators(self):
        self.write("test_labels.py", """
import pytest
@pytest.mark.parametrize("i", [10, 20], ids=(name for name in ["first"]))
def test_generator(i): pass
@pytest.mark.parametrize("i", [12], ids=[])
def test_empty(i): pass
""")
        self.cli("--builtin", "pytest", "test_labels.py::test_generator[first]")
        self.cli("--builtin", "pytest", "test_labels.py::test_generator[20]")
        self.cli("--builtin", "pytest", "test_labels.py::test_empty[12]")
        for ids in ("['short']", "[None, {}]"):
            self.write("test_labels.py", f"import pytest\n@pytest.mark.parametrize('i', [0, 1], ids={ids})\n"
                       "def test_bad(i): pass\n")
            self.cli("--builtin", "pytest", code=1)

    def test_compiled_standalones(self):
        names = ["ledger.test.c", "ledger_test.cpp", "ledger_spec.cpp", "ledger.test.mjs"]
        for compiler, file in [
            ("rustc", "ledger_test.rs"), ("go", "ledger_test.go"), ("ruby", "ledger_test.rb"),
            ("swift", "LedgerTests.swift"),
        ]:
            if shutil.which(compiler):
                names.append(file)
        result = self.report("--builtin", *(FILES / name for name in names))
        self.assertEqual(result["passed"], len(names))
        self.assertIn("AccountForEveryCent", result["results"][1]["attempts"][0]["stdout"])

    def test_build_failure_and_failing_assertion_are_visible(self):
        self.write("broken.test.c", "int main( {")
        self.write("wrong.test.cpp", '#include <gtest/gtest.h>\nTEST(Cents, Broken) { ASSERT_EQ(1, 2); }')
        result = self.report("broken.test.c", "wrong.test.cpp", code=1)
        self.assertIn("build failed", result["results"][0]["attempts"][0]["reason"])
        self.assertIn("assertion failed", result["results"][1]["attempts"][0]["stderr"])
        self.assertEqual(len(list(self.cwd.iterdir())), 2)

    def test_compiled_panel_separates_build_flags_and_reuses_one_binary(self):
        self.write("sum.c", '#include <stdio.h>\nint main(int n, char **args) { puts(args[1]); return 0; }')
        self.write("theranos.json", {"panels": [{"name": "echo", "targets": [
            {"framework": "c", "args": ["sum.c", "-O1"]}],
            "samples": [{"name": str(i), "args": [str(i)], "stdout": str(i)} for i in range(10)]}]})
        result = self.report("-j", "1")
        self.assertEqual(result["passed"], 10)
        self.assertGreater(result["results"][0]["build_ms"], 0)
        self.assertFalse(any(r["build_ms"] for r in result["results"][1:]))
        direct = self.report("c", "sum.c", "--", "literal argument")
        self.assertEqual(direct["results"][0]["attempts"][0]["stdout"], "literal argument\n")
        self.write("sum.c", "not valid C\n")
        failed = self.report("-j", "1", code=1)
        self.assertEqual(failed["failed"], 10)
        self.assertTrue(all("build failed" in r["attempts"][0]["reason"] for r in failed["results"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
