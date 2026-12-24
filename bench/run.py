#!/usr/bin/env python3
"""Measure the same 12 real processes, with and without Theranos."""
import argparse
import json
import platform
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "theranos"


def command(args, cwd=ROOT):
    return subprocess.run(
        args, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30
    )


def measure(passes):
    plan = json.loads(command([BIN, "list", "--json"]).stdout)
    checks = plan["checks"]

    def launch(check):
        return command(check["run"], ROOT / check["cwd"])

    def direct(workers=1):
        if workers == 1:
            results = list(map(launch, checks))
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(launch, checks))
        outputs = []
        for check, result in zip(checks, results):
            spec = check["expected"]
            if result.returncode != spec["exit"]:
                raise RuntimeError(f"{check['name']}: {result.stderr}")
            for key in ("stdout", "stderr"):
                want = spec[key]
                if want is not None and getattr(result, key).removesuffix("\n") != want:
                    raise RuntimeError(f"{check['name']}: {key} mismatch")
            if check["reference"] is not None and result.stdout != outputs[check["reference"]]:
                raise RuntimeError(f"{check['name']}: reference mismatch")
            outputs.append(result.stdout)

    def theranos(workers):
        result = command([BIN, "--json", "-j", str(workers)])
        if result.returncode or json.loads(result.stdout)["passed"] != len(checks):
            raise RuntimeError(result.stdout + result.stderr)

    methods = [
        ("Direct serial", direct),
        ("Theranos -j 1", lambda: theranos(1)),
        ("Direct 4 workers", lambda: direct(4)),
        ("Theranos -j 4", lambda: theranos(4)),
    ]
    timings = {name: [] for name, _ in methods}
    for _, run in methods:
        run()
    for i in range(passes):
        # Rotate order to spread cache and thermal effects.
        shift = i % len(methods)
        for name, run in methods[shift:] + methods[:shift]:
            start = time.perf_counter_ns()
            run()
            timings[name].append((time.perf_counter_ns() - start) / 1e6)

    print(f"{platform.system()} {platform.machine()} · {len(checks)} processes · {passes} timed runs + 1 warm-up")
    medians = {name: statistics.median(samples) for name, samples in timings.items()}
    for name, ms in medians.items():
        print(f"{name:16s} {ms:7.1f} ms median")
    print(f"Direct serial / Theranos -j 4: {medians['Direct serial'] / medians['Theranos -j 4']:.2f}×")
    print(f"Direct 4 workers / Theranos -j 4: {medians['Direct 4 workers'] / medians['Theranos -j 4']:.2f}×")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", default=9, type=int)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    measure(args.runs)
