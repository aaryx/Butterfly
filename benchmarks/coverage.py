"""Measure line coverage of the Butterfly package with the standard library.

``coverage``/``pytest`` are deliberately not dependencies of this project, so
this harness drives :mod:`trace` over the real unittest suite and reports
executed statements per module.

    python benchmarks/coverage.py            # per-module table + total
    python benchmarks/coverage.py --json

Coverage is reported as executed statements / executable statements of the
measured file set. It is one input to a release decision, never a substitute for
one: a high percentage with weak assertions means nothing.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
import trace
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.join(ROOT, "butterfly")


def _codes(code):
    """Yield ``code`` and every code object nested inside it."""
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _codes(const)


def _executable_lines(path: str) -> set[int]:
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    root = compile(source, path, "exec")
    lines: set[int] = set()
    for code in _codes(root):
        lines.update(line for _, _, line in code.co_lines() if line is not None)
    return lines


def run_suite() -> unittest.result.TestResult:
    sys.path.insert(0, ROOT)
    suite = unittest.TestLoader().discover(os.path.join(ROOT, "tests"), top_level_dir=ROOT)
    stream = io.StringIO()
    return unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)


#: In-process CLI invocations. The CLI test-suite spawns a subprocess, which
#: ``trace`` cannot instrument, so ``cli.py`` would otherwise be reported as 0%
#: no matter how well it is tested. These commands exercise the same parser and
#: handlers in-process purely to measure them.
CLI_SEQUENCE: list[list[str]] = [
    ["version"],
    ["version", "--format", "json"],
    ["init"],
    ["doctor"],
    ["doctor", "--format", "json"],
    ["index"],
    ["status"],
    ["status", "--format", "json"],
    ["analyze", "--base", "HEAD~1", "--head", "HEAD", "--format", "json"],
    ["analyze", "--base", "HEAD~1", "--head", "HEAD"],
    ["analyze", "--base", "HEAD~1", "--head", "HEAD", "--format", "markdown"],
    ["analyze", "--base", "HEAD~1", "--head", "HEAD", "--format", "sarif"],
    ["diff", "--base", "HEAD~1", "--head", "HEAD"],
    ["impact", "--symbol", "app.services.payments.process_payment"],
    ["impact", "--file", "app/services/payments.py", "--format", "json"],
    ["impact", "--symbol", "app.services.payments.process_payment", "--format", "markdown"],
    ["explain", "IMPACT-0001"],
    ["explain", "IMPACT-9999"],
    ["slice", "IMPACT-0001"],
    ["slice", "IMPACT-0001", "--include-source", "--format", "json"],
    ["slice", "IMPACT-9999"],
    ["graph", "--format", "dot"],
    ["graph", "--format", "json"],
    ["coverage"],
    ["coverage", "--format", "json"],
    ["tests", "--base", "HEAD~1", "--head", "HEAD"],
    ["tests", "--base", "HEAD~1", "--head", "HEAD", "--format", "json"],
    ["policy", "check"],
    ["policy", "check", "--strict"],
    ["policy", "check", "--strict", "--scope", "change"],
    ["check", "--base", "HEAD~1", "--head", "HEAD"],
    ["check", "--base", "HEAD~1", "--head", "HEAD", "--strict", "--format", "json"],
    ["check", "--base", "HEAD~1", "--head", "HEAD", "--strict", "--scope", "change", "--format", "json"],
    ["simulate", "--remove", "app.services.payments.process_payment"],
    ["simulate", "--remove", "app.services.payments.process_payment", "--format", "json"],
    ["report", "--format", "markdown"],
    ["report", "--format", "sarif"],
    ["cache", "status"],
    ["cache", "status", "--format", "json"],
    ["cache", "clear"],
    ["init", "--force"],
    ["analyze", "--staged"],
    ["analyze", "--working-tree"],
    ["nonsense"],
]


def run_cli_in_process() -> dict:
    """Exercise the CLI in-process so ``trace`` can measure ``cli.py``."""
    import contextlib
    import tempfile

    sys.path.insert(0, ROOT)
    from tests.support import build_repo
    from butterfly.cli import main

    results: dict[str, int] = {}
    with tempfile.TemporaryDirectory(prefix="butterfly-cov-") as tmp:
        from pathlib import Path

        repo = build_repo(Path(tmp), scenario="signature-change")
        for argv in CLI_SEQUENCE:
            buffer = io.StringIO()
            try:
                with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
                    code = main(["--path", str(repo), *argv])
            except SystemExit as exc:  # argparse usage errors
                code = int(exc.code or 0)
            except Exception as exc:  # recorded, never hidden
                code = f"exception:{type(exc).__name__}"
            results[" ".join(argv)] = code
    return results


def measure() -> dict:
    tracer = trace.Trace(count=1, trace=0, ignoredirs=[sys.prefix, sys.exec_prefix])

    def measured() -> tuple[unittest.result.TestResult, dict]:
        import importlib
        import butterfly as bf_pkg

        importlib.reload(bf_pkg)
        return run_suite(), run_cli_in_process()

    start = time.perf_counter()
    result, cli_results = tracer.runfunc(measured)
    elapsed = time.perf_counter() - start
    counts = tracer.results().counts

    executed: dict[str, set[int]] = {}
    for (filename, lineno), hits in counts.items():
        if hits <= 0:
            continue
        executed.setdefault(os.path.normcase(os.path.abspath(filename)), set()).add(lineno)

    modules = []
    total_exec = total_all = 0
    for name in sorted(os.listdir(PACKAGE)):
        if not name.endswith(".py"):
            continue
        path = os.path.join(PACKAGE, name)
        executable = _executable_lines(path)
        hit = executed.get(os.path.normcase(os.path.abspath(path)), set())
        covered = len(executable & hit)
        total_exec += covered
        total_all += len(executable)
        modules.append(
            {
                "module": name,
                "statements": len(executable),
                "covered": covered,
                "percent": round(100.0 * covered / len(executable), 1) if executable else 100.0,
            }
        )
    modules.sort(key=lambda row: row["percent"])
    return {
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "suite_seconds": round(elapsed, 1),
        "statements": total_all,
        "covered": total_exec,
        "percent": round(100.0 * total_exec / total_all, 1) if total_all else 0.0,
        "modules": modules,
        "cli_exit_codes": cli_results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure Butterfly line coverage")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = measure()
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    print(f"tests: {report['tests_run']} run, {report['failures']} failures, "
          f"{report['errors']} errors, {report['skipped']} skipped "
          f"in {report['suite_seconds']}s")
    print(f"line coverage: {report['covered']}/{report['statements']} "
          f"= {report['percent']}%\n")
    print("| module | statements | covered | percent |")
    print("|---|---|---|---|")
    for row in report["modules"]:
        print(f"| {row['module']} | {row['statements']} | {row['covered']} | {row['percent']}% |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
