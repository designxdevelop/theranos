"""Opt-in smoke tests against actual installed runners (see README)."""
import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parents[1] / "theranos"
SPECS = {
    "vitest": ("sum.test.mjs", 'import { test, expect } from "vitest"; test("sum", () => expect(2+2).toBe(4));'),
    "jest": ("sum.test.js", 'test("sum", () => expect(2+2).toBe(4));', "--runInBand"),
    "mocha": ("test/sum.js", 'it("sum", () => require("node:assert/strict").equal(2+2, 4));'),
    "ava": ("sum.test.mjs", 'import test from "ava"; test("sum", t => t.is(2+2, 4));'),
    "jasmine": ("spec/sum.spec.js", 'it("sum", () => expect(2+2).toBe(4));', "spec/sum.spec.js"),
    "playwright": ("sum.spec.js", 'const {test, expect} = require("@playwright/test"); test("sum", () => expect(2+2).toBe(4));'),
    "bun": ("sum.test.ts", 'import {test, expect} from "bun:test"; test("sum", () => expect(2+2).toBe(4));'),
    "pytest": ("test_sum.py", "def test_sum(): assert 2+2 == 4\n", "-q"),
    "unittest": ("test_sum.py", "import unittest\nclass Sum(unittest.TestCase):\n    def test_sum(self): self.assertEqual(2+2, 4)\n"),
    "nose2": ("test_sum.py", "import unittest\nclass Sum(unittest.TestCase):\n    def test_sum(self): self.assertEqual(2+2, 4)\n"),
    "django": ("test_sum.py", "from django.test import SimpleTestCase\nclass Sum(SimpleTestCase):\n    def test_sum(self): self.assertEqual(2+2, 4)\n"),
    "rspec": ("spec/sum_spec.rb", "RSpec.describe 'sum' do\n  it('adds') { expect(2+2).to eq(4) }\nend\n"),
    "ctest": ("CTestTestfile.cmake", 'add_test(sum "sh" "-c" "test $((2+2)) = 4")\n'),
    "cargo": ("src/lib.rs", "#[test] fn adds() { assert_eq!(2+2, 4); }"),
    "go": ("sum_test.go", 'package sum\nimport "testing"\nfunc TestSum(t *testing.T) { if 2+2 != 4 { t.Fatal("sum") } }\n'),
    "node": ("sum.test.mjs", 'import test from "node:test"; import assert from "node:assert/strict"; test("sum", () => assert.equal(2+2, 4));'),
    "deno": ("sum_test.ts", 'Deno.test("sum", () => { if (2+2 !== 4) throw Error("sum"); });'),
    "minitest": ("test/sum_test.rb", 'require "minitest/autorun"\nclass Sum < Minitest::Test\n  def test_sum; assert_equal 4, 2+2; end\nend\n'),
    "phpunit": ("SumTest.php", "<?php\nfinal class SumTest extends PHPUnit\\Framework\\TestCase { public function testSum(): void { self::assertSame(4, 2+2); } }\n", "SumTest.php"),
    "pest": ("tests/SumTest.php", "<?php\nit('adds', function () { expect(2+2)->toBe(4); });\n", "tests/SumTest.php"),
    "mix": ("test/sum_test.exs", 'defmodule SumTest do\n  use ExUnit.Case\n  test "sum" do\n    assert 2+2 == 4\n  end\nend\n'),
    "maven": ("src/test/java/SumTest.java", "import org.junit.jupiter.api.Test; public class SumTest { @Test void sum() { org.junit.jupiter.api.Assertions.assertEquals(4, 2+2); } }\n", "-q", "-B"),
    "gradle": ("src/test/java/SumTest.java", "import org.junit.Test; public class SumTest { @Test public void sum() { org.junit.Assert.assertEquals(4, 2+2); } }\n", "--no-daemon"),
    "dotnet": ("Sum.cs", "public class SumTests { [Xunit.Fact] public void Adds() { Xunit.Assert.Equal(4, 2+2); } }\n"),
    "swift": ("Tests/SumTests/SumTests.swift", 'import Testing\n@Test func adds() { #expect(2+2 == 4) }\n'),
    "rust": ("sum.rs", "#[test] fn adds() { assert_eq!(2+2, 4); }", "sum.rs"),
    "c": ("sum.c", "int main(void) { return 2+2 != 4; }\n", "sum.c"),
    "cpp": ("sum.cpp", "#include <gtest/gtest.h>\nTEST(Sum, Adds) { EXPECT_EQ(2+2, 4); }\n", "sum.cpp", "-lgtest_main", "-lgtest", "-lpthread"),
    "shell": ("test.sh", 'test "$((2+2))" = 4\n', "test.sh"),
    "cypress": ("cypress/e2e/sum.cy.js", 'it("adds", () => { expect(2+2).to.equal(4); });\n', "--browser", "electron"),
    "sbt": ("src/test/scala/SumSuite.scala", 'class SumSuite extends munit.FunSuite { test("add") { assertEquals(2+2, 4) } }\n'),
    "dart": ("test/sum_test.dart", "import 'package:test/test.dart';\nvoid main() { test('sum', () { expect(2+2, 4); }); }\n"),
    "flutter": ("test/sum_test.dart", "import 'package:flutter_test/flutter_test.dart';\nvoid main() { test('sum', () { expect(2+2, 4); }); }\n"),
    "zig": ("sum.zig", 'const std = @import("std"); test "sum" { try std.testing.expectEqual(4, 2+2); }\n'),
    "blood": ("src/sum_tests.blood", 'namespace sum\ntest "sum" { let total: i64 = 2+2; assert total == 4 }\n'),
    "swift-file": ("SumTests.swift", "import XCTest\nfinal class SumTests: XCTestCase { func testSum() { XCTAssertEqual(2+2, 4) } }\n", "SumTests.swift"),
    "rust-bin": ("sum.rs", "fn main() { assert_eq!(2+2, 4); }\n", "sum.rs"),
    "swift-bin": ("sum.swift", "import Foundation\nexit(2+2 == 4 ? 0 : 1)\n", "sum.swift"),
    "go-bin": ("sum.go", 'package main\nimport "os"\nfunc main() { if 2+2 != 4 { os.Exit(1) } }\n', "sum.go"),
    "blood-bin": ("src/sum.blood", "namespace sum\npub fn main() -> u8 { let total: i64 = 2+2; if total == 4 { 0 } else { 1 } }\n"),
}

# Minimal, isolated projects; the build tools may download their dependencies.
PROJECTS = {
    "mix": {
        "mix.exs": 'defmodule Sum.MixProject do\n  use Mix.Project\n  def project, do: [app: :sum, version: "0.1.0"]\nend\n',
        "test/test_helper.exs": "ExUnit.start()\n",
    },
    "maven": {"pom.xml": """<project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion><groupId>example</groupId><artifactId>sum</artifactId><version>1.0</version>
      <properties><maven.compiler.source>11</maven.compiler.source><maven.compiler.target>11</maven.compiler.target></properties>
      <dependencies><dependency><groupId>org.junit.jupiter</groupId><artifactId>junit-jupiter</artifactId>
        <version>5.11.4</version><scope>test</scope></dependency></dependencies>
      <build><plugins><plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-surefire-plugin</artifactId>
        <version>3.5.2</version></plugin></plugins></build>
    </project>"""},
    "gradle": {
        "settings.gradle": "rootProject.name = 'sum'\n",
        "build.gradle": "apply plugin: 'java'\nrepositories { mavenCentral() }\ndependencies { testImplementation 'junit:junit:4.13.2' }\n",
    },
    "dotnet": {"SumTests.csproj": """<Project Sdk="Microsoft.NET.Sdk">
      <PropertyGroup><TargetFramework>net8.0</TargetFramework><IsTestProject>true</IsTestProject></PropertyGroup>
      <ItemGroup>
        <PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.12.0" />
        <PackageReference Include="xunit" Version="2.9.3" />
        <PackageReference Include="xunit.runner.visualstudio" Version="2.8.2" />
      </ItemGroup>
    </Project>"""},
    "swift": {"Package.swift": '// swift-tools-version: 6.0\nimport PackageDescription\nlet package = Package(name: "Sum", platforms: [.macOS(.v13)], targets: [.testTarget(name: "SumTests")])\n'},
    "blood": {"package.blood": 'Package { name: "sum" }\n'},
    "blood-bin": {"package.blood": 'Package { name: "sum", entry: "sum.main" }\n'},
    "cypress": {"cypress.config.js": "module.exports = {e2e: { supportFile: false }, video: false};\n"},
    "sbt": {
        "build.sbt": 'scalaVersion := "2.13.16"\nlibraryDependencies += "org.scalameta" %% "munit" % "1.1.0" % Test\n',
        "project/build.properties": "sbt.version=1.10.11\n",
    },
    "dart": {"pubspec.yaml": "name: sum\nenvironment:\n  sdk: ^3.7.0\ndev_dependencies:\n  test: ^1.25.0\n"},
    "flutter": {"pubspec.yaml": "name: sum\nenvironment:\n  sdk: ^3.7.0\ndev_dependencies:\n  flutter_test:\n    sdk: flutter\n"},
    "zig": {"build.zig": """const std = @import("std");
pub fn build(b: *std.Build) void {
    const tests = b.addTest(.{ .root_module = b.createModule(.{
        .root_source_file = b.path("sum.zig"),
        .target = b.standardTargetOptions(.{}),
        .optimize = b.standardOptimizeOption(.{}),
    }) });
    b.step("test", "Run tests").dependOn(&b.addRunArtifact(tests).step);
}
"""},
}


def check(framework, deps, fetch):
    with tempfile.TemporaryDirectory(prefix="theranos-smoke-") as temp:
        root = Path(temp)
        file, source, *args = SPECS[framework]
        target = root / file
        target.parent.mkdir(parents=True, exist_ok=True)
        for path, content in PROJECTS.get(framework, {}).items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(content)
        if framework == "dart":
            subprocess.run(["dart", "pub", "get"], cwd=root, check=True, timeout=150, stdout=subprocess.DEVNULL)
        if file.endswith(".php") and deps and (deps / "vendor").is_dir():
            # Composer uses __DIR__ paths in autoload scripts; keep paths local.
            shutil.copytree(deps / "vendor", root / "vendor")
            shutil.copyfile(deps / "composer.json", root / "composer.json")
        if file.endswith((".js", ".mjs", ".ts")):
            if framework != "jest" or not fetch:
                (root / "package.json").write_text('{"name":"sample","private":true}')
            if deps and not fetch:
                (root / "node_modules").symlink_to(deps / "node_modules", target_is_directory=True)
        if file.endswith(".py") and deps and not fetch and (deps / ".venv").is_dir():
            (root / ".venv").symlink_to(deps / ".venv", target_is_directory=True)
        if framework == "django":
            (root / "manage.py").write_text(
                'from django.conf import settings\nsettings.configure(INSTALLED_APPS=[], SECRET_KEY="test")\n'
                "from django.core.management import execute_from_command_line\nexecute_from_command_line()\n"
            )
        if framework == "cargo":
            (root / "Cargo.toml").write_text('[package]\nname="sum"\nversion="0.1.0"\nedition="2021"\n')
        if framework == "go":
            (root / "go.mod").write_text('module example.org/sum\n\ngo 1.20\n')
        for valid in (True, False):
            # Change the file size too. Python caches bytecode by seconds/size.
            target.write_text(source if valid else source.replace("2+2", "2+30"))
            proc = subprocess.run(
                [BIN, "--json", "--fetch" if fetch else "--native", framework, *args],
                cwd=root, text=True, capture_output=True, timeout=150,
            )
            if proc.returncode != (0 if valid else 1):
                raise RuntimeError(f"{framework} ({valid=}): {proc.stdout}{proc.stderr}")
            [row] = json.loads(proc.stdout)["results"]
            engine = "temporary" if fetch else "swift" if framework == "swift-file" else "native"
            if row["check"]["engine"] != engine:
                raise RuntimeError(f"{framework}: unexpected engine: {row['check']['engine']}")
            if row["status"] != ("pass" if valid else "fail"):
                raise RuntimeError(f"{framework}: unexpected status: {row['status']}")
        # Native runners may write caches (e.g. node_modules/.vite) themselves.
        modules = root / "node_modules"
        if fetch and ((modules.is_dir() and any(not p.name.startswith(".") for p in modules.iterdir()))
                      or (root / ".venv").exists() or (root / "package-lock.json").exists()):
            raise RuntimeError(f"{framework} left a local dependency install")
        print(f"PASS {framework}: detected both outcomes", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deps", type=Path, help="Root with node_modules, .venv or Composer vendor/")
    parser.add_argument("--fetch", action="store_true", help="Test temporary runners (uses network)")
    parser.add_argument("framework", choices=list(SPECS), nargs="+")
    options = parser.parse_args()
    errors = []
    for name in options.framework:
        try:
            check(name, options.deps.resolve() if options.deps else None, options.fetch)
        except (RuntimeError, subprocess.SubprocessError, OSError) as error:
            print(str(error)[:1800], flush=True)
            errors.append(name)
    if errors:
        raise SystemExit("Failed: " + ", ".join(errors))
