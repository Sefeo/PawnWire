# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Run the offline test modules side by side, each in its own process.

    py -3 -m tests.offline [module ...]

A module is named like test_motion, tests.test_motion or tests/test_motion.py. No name means all.
"""
import re
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# unittest only counts skipped tests, so the child also writes each one and its reason.
CHILD = """import sys, unittest
done = unittest.main(module=None, argv=["unittest", sys.argv[1]], exit=False).result
for test, reason in done.skipped:
    print("SKIPPED", test.id(), reason, sep="\\t", file=sys.stderr)
sys.exit(not done.wasSuccessful())
"""


def run(name):
    """(name, tests run, tests skipped, passed, output, [(test, reason)] of the skipped)"""
    try:
        done = subprocess.run([sys.executable, "-c", CHILD, "tests." + name], cwd=ROOT, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, errors="replace", timeout=600)
    except subprocess.TimeoutExpired:
        return name, 0, 0, False, "no result after 600 s", []
    ran = re.findall(r"^Ran (\d+) tests? in", done.stdout, re.M)
    skipped = re.findall(r"^(?:OK|FAILED) .*skipped=(\d+)", done.stdout, re.M)
    count = int(ran[-1]) if ran else 0
    reasons = [tuple(line.split("\t", 2)[1:]) for line in done.stdout.splitlines() if line.startswith("SKIPPED\t")]
    return name, count, int(skipped[-1]) if skipped else 0, done.returncode == 0 and count > 0, done.stdout, reasons


# Concurrent file staging and builds contend for disk and can starve the rehearsal's process checks.
PRIORITY = ("test_rehearsal.StepsTest", "test_rehearsal.ResumeTest", "test_install_update.ChangedMeanwhileTest",
            "test_install", "test_install_update.ExampleTest", "test_install_untrusted", "test_install_rebuild",
            "test_install_update.LauncherTest", "test_rehearsal.CookTest", "test_install_update.ElsewhereTest",
            "test_install_killed_build", "test_install_runs", "test_versions", "test_powershell")


def parts(name):
    if name not in ("test_install_update", "test_rehearsal"):
        return [name]
    suite = unittest.defaultTestLoader.loadTestsFromName("tests." + name)
    jobs = []
    for group in suite:
        if not isinstance(group, unittest.TestSuite):
            return [name]  # Let the child report an import or discovery failure.
        tests = list(group)
        if tests:
            cls = tests[0].id().removeprefix("tests.").rsplit(".", 1)[0]
            if cls == "test_install_update.UpdateTest":
                jobs.extend(test.id().removeprefix("tests.") for test in tests)
            else:
                jobs.append(cls)
    return jobs or [name]


def priority(name):
    return PRIORITY.index(name) if name in PRIORITY else len(PRIORITY)


def timed(name):
    start = time.monotonic()
    result = run(name)
    return result, time.monotonic() - start


def main(names):
    names = [re.sub(r"^tests[./\\]|\.py$", "", name) for name in names]
    names = names or sorted(path.stem for path in (ROOT / "tests").glob("test_*.py"))
    sys.stdout.reconfigure(errors="replace")
    jobs = sorted((part for name in names for part in parts(name)), key=priority)
    results = []
    with ThreadPoolExecutor(4) as staging, ThreadPoolExecutor(6) as other:
        pending = []
        for job in jobs:
            pool = staging if job.startswith(("test_install", "test_rehearsal")) else other
            pending.append(pool.submit(timed, job))
        for future in as_completed(pending):
            result, elapsed = future.result()
            results.append(result)
            print(f"{elapsed:6.2f} s  {result[0]}  ({result[1]} tests)", flush=True)
    failed = 0
    for name, count, _, passed, output, _ in results:
        if not passed:
            failed += 1
            print(f"FAIL {name}" + ("" if count else " (no tests ran)"))
            print(output.rstrip())
    for test, reason in (row for result in results for row in result[5]):
        print(f"skipped {test}: {reason}")
    print(f"{sum(r[1] for r in results)} tests, {sum(r[2] for r in results)} skipped, "
          f"{len(names)} modules, {failed} failed")
    return 1 if failed or not results else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
