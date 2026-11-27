"""Deterministic stdlib hostile-input fuzzer for Butterfly parsers (Phase 8).

Note: `atheris` (libFuzzer extension) is not installed in this environment; this
harness runs a deterministic seed-driven grammar + byte-mutation fuzzer purely
on Python standard library across the untrusted input boundaries:
  1. `pyextract.extract_python` (Python AST / encoding / nesting limits)
  2. `contracts.parse_sql` & `parse_migration` & `parse_openapi` & `parse_config_keys`
  3. `simulate.parse_patch` & `apply_patches`
  4. `config._validate_config` / `load_config` & `policy.validate_policy`
  5. `report.render` (human / markdown / json / sarif on hostile strings)

Usage:
  python benchmarks/fuzz.py
  python benchmarks/fuzz.py --iterations 500
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from butterfly.architecture import parse_architecture_spec
from butterfly.behavior import classify_python_behavior, classify_text_slice_behavior
from butterfly.config import load_config
from butterfly.contracts import diff_openapi, parse_config_keys, parse_migration, parse_openapi, parse_sql
from butterfly.engine import redact_secrets
from butterfly.errors import ConfigError, PatchError
from butterfly.evidence import EvidenceError, parse_evidence_text
from butterfly.policy import validate_policy
from butterfly.pyextract import extract_python
from butterfly.report import render
from butterfly.simulate import apply_patches, parse_patch
from butterfly.workspace import parse_workspace_manifest


def _mutate_text(rng: random.Random, seeds: list[str]) -> str:
    base = rng.choice(seeds)
    mode = rng.choice(["splice", "repeat", "bytes", "unicode", "nested", "truncate"])
    if mode == "splice" and len(base) > 2:
        a = rng.randint(0, len(base))
        b = rng.randint(0, len(base))
        other = rng.choice(seeds)
        return base[:a] + other[:b] + base[a:]
    if mode == "repeat":
        chunk = rng.choice(["(", ")", "{", "}", "[", "]", "\n    if x:", "SELECT ", "a.", "/* ", "*/", "@dec\n", "../"])
        return chunk * rng.randint(10, 400) + base
    if mode == "bytes":
        raw = bytearray(base.encode("utf-8", errors="replace"))
        for _ in range(rng.randint(1, max(2, len(raw) // 8))):
            idx = rng.randrange(0, max(1, len(raw)))
            if raw:
                raw[idx] = rng.randint(0, 255)
        return raw.decode("utf-8", errors="replace")
    if mode == "unicode":
        hostile = ["\x00", "\x1b[31m", "\u202e", "\u200b", "🧪", "é", "\r\n", "\x7f", "\\x00"]
        return rng.choice(hostile) * rng.randint(1, 20) + base + rng.choice(hostile)
    if mode == "nested":
        depth = rng.randint(20, 220)
        return ("(" * depth) + "x" + (")" * depth)
    cut = rng.randint(0, len(base))
    return base[:cut]


def fuzz_pyextract(rng: random.Random, n: int) -> list[dict[str, Any]]:
    seeds = [
        "from . import x\ndef f(a: int = 1):\n    return a\n",
        "class A(B):\n    @router.get('/x')\n    def m(self): self.x.y()\n",
        "from pkg import *\nval = [i for i in items]\n",
        "def o():\n  def i():\n    nonlocal z\n    global g\n    return g()\n  return i\n",
        "importlib.import_module(x)\neval('1')\n",
        ("def deep():\n" + "    if True:\n" * 60 + "        pass\n"),
    ]
    failures: list[dict[str, Any]] = []
    for i in range(n):
        src = _mutate_text(rng, seeds)
        if i % 25 == 0:
            # Deeply nested AST approaching recursion limits
            src = "def f():\n" + "    try:\n" * 180 + "        pass\n" + "    except Exception:\n        pass\n" * 180
        try:
            res = extract_python(f"fuzz_{i}.py", f"fuzz_{i}", src, "deadbeef")
            assert res.status in ("ok", "parse_error")
        except Exception as exc:
            failures.append({"target": "pyextract", "iter": i, "error": repr(exc), "sample": src[:120]})
    return failures


def fuzz_contracts(rng: random.Random, n: int) -> list[dict[str, Any]]:
    sql_seeds = [
        "CREATE TABLE t (id INTEGER, v TEXT);",
        "ALTER TABLE t DROP COLUMN v;",
        "INSERT INTO t (a, b) VALUES (1, 2);",
        "WITH cte AS (SELECT x FROM y) SELECT a FROM cte JOIN z ON cte.x=z.id;",
        "SELECT * FROM (SELECT 1);",
    ]
    api_seeds = [
        '{"openapi":"3.0.3","paths":{"/x":{"get":{"responses":{"200":{"description":"ok"}}}}}}',
        '{"paths": null, "info": [1, 2, 3]}',
        'openapi: 3.0.0\npaths:\n  /x:\n    get: {}',
    ]
    cfg_seeds = [
        '{"a":{"b":1},"arr":[1,2]}',
        'KEY=value\n# comment\nSECRET_TOKEN = "abc"\n',
        '[tool]\nname = "x"\nitems = [1, 2]\n',
    ]
    failures: list[dict[str, Any]] = []
    for i in range(n):
        sql = _mutate_text(rng, sql_seeds)
        try:
            parse_sql(sql, {"t": {"id", "v"}})
            parse_migration(sql)
        except Exception as exc:
            failures.append({"target": "sql", "iter": i, "error": repr(exc), "sample": sql[:120]})
        api = _mutate_text(rng, api_seeds)
        try:
            parse_openapi(api)
        except Exception as exc:
            failures.append({"target": "openapi", "iter": i, "error": repr(exc), "sample": api[:120]})
        cfg = _mutate_text(rng, cfg_seeds)
        lang = rng.choice(["config-json", "config-toml", "env", "config-yaml", "config-ini"])
        try:
            parse_config_keys(cfg, lang)
        except Exception as exc:
            failures.append({"target": f"config:{lang}", "iter": i, "error": repr(exc), "sample": cfg[:120]})
    return failures


def fuzz_patches(rng: random.Random, n: int) -> list[dict[str, Any]]:
    seeds = [
        "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n-x = 1\n+x = 2\n y = 3\n",
        "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+x = 1\n",
        "--- a/../../../etc/passwd\n+++ b/../../../etc/passwd\n@@ -1 +1 @@\n-a\n+b\n",
    ]
    failures: list[dict[str, Any]] = []
    for i in range(n):
        patch_text = _mutate_text(rng, seeds)
        try:
            patches = parse_patch(patch_text)
            apply_patches({"app.py": "x = 1\ny = 3\n"}, patches)
        except (ValueError, PatchError):
            pass
        except Exception as exc:
            failures.append({"target": "patch", "iter": i, "error": repr(exc), "sample": patch_text[:120]})
    return failures


def fuzz_config_policy(rng: random.Random, n: int) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="butterfly-fuzz-") as td:
        tmp = Path(td)
        (tmp / ".butterfly").mkdir()
        for i in range(n):
            payload = rng.choice([
                json.dumps({"schema_version": rng.choice([1, 2, "1", None, -1]), "roots": rng.choice([["."], ["/etc"], ["../out"], "bad", [123]])}),
                "{corrupt",
                json.dumps({rng.choice(["unknown_key", "max_files"]): rng.choice([0, -5, "ten", 999999999, None])}),
            ])
            (tmp / ".butterfly" / "config.json").write_text(payload, encoding="utf-8", errors="replace")
            try:
                load_config(str(tmp))
            except ConfigError:
                pass
            except Exception as exc:
                failures.append({"target": "config", "iter": i, "error": repr(exc), "sample": payload[:120]})

            pol = rng.choice([
                {"schema_version": 1, "unknown_handling": rng.choice(["fail", "warn", "bad"]), "rules": []},
                {"schema_version": 1, "rules": [{"id": "X", "type": "bad_type", "verdict": "fail"}]},
                "not a dict",
                {"rules": "bad"},
            ])
            try:
                validate_policy(pol)  # type: ignore[arg-type]
            except ConfigError:
                pass
            except Exception as exc:
                failures.append({"target": "policy", "iter": i, "error": repr(exc), "sample": repr(pol)[:120]})
    return failures


def fuzz_report(rng: random.Random, n: int) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    for i in range(n):
        bad_str = _mutate_text(rng, ["app\x1b[31m.py", "evil\u202ename\x00", "a\nb\rc", "x\"y\\z"])
        doc = {
            "tool": {"name": "butterfly", "version": "0.1.0", "schema_version": 1},
            "comparison": {"mode": "working-tree", "base": "HEAD", "head": "wt"},
            "status": "PARTIAL",
            "change_set": {"summary": {"changed_entities": 1}, "changes": [], "file_changes": []},
            "impact": {
                "summary": {"changed_entities": 1, "direct_dependents": 1, "transitive_dependents": 0, "potential_breakages": 1, "relevant_tests": 0},
                "truncated": False,
                "findings": [{
                    "impact_id": f"IMPACT-{i:04d}",
                    "rule": "R2-SIGNATURE-CALLERS",
                    "severity": "high",
                    "consequence": "confirmed_dependency",
                    "confidence": "statically_resolved",
                    "depth": 1,
                    "change": {"qualname": bad_str, "category": "signature_changed", "detail": bad_str},
                    "affected": {"qualname": bad_str, "kind": "function", "location": {"path": bad_str, "line": 1}},
                    "evidence": {
                        "path": [{"from": bad_str, "edge": "calls", "location": {"path": bad_str, "line": 1}}],
                        "limitations": [bad_str],
                    },
                    "limitations": [],
                }],
            },
            "tests": {"mode": "targeted", "selected": [], "reasons": []},
            "coverage": {"call_sites": 1, "call_edges": 1, "unresolved_by_category": {}},
            "limitations": {"blocking": 1, "blocking_codes": ["X"], "items": [{"code": "X", "severity": "blocking", "message": bad_str}]},
            "unresolved": [],
            "parse_errors": [],
            "diagnostics": [],
            "workflows": [],
            "graphs": {},
            "files": {},
            "policy": {"verdict": "WARN", "scope": "repository", "effective_status": "PARTIAL", "global_status": "PARTIAL", "triggered": ["X"], "note": bad_str},
        }
        for fmt in ("human", "markdown", "json", "sarif"):
            try:
                out = render(doc, fmt)
                if fmt in ("json", "sarif"):
                    json.loads(out)
                elif fmt == "human":
                    assert "\x1b" not in out and "\u202e" not in out, "terminal control/bidi leak"
            except Exception as exc:
                failures.append({"target": f"report:{fmt}", "iter": i, "error": repr(exc), "sample": bad_str[:80]})
    return failures


def fuzz_behavior_and_secrets(rng: random.Random, n: int) -> list[dict[str, Any]]:
    py_seeds = [
        "def f(x: int = 1):\n    if x > 0 and is_authorized(x):\n        return x\n    raise ValueError('bad')\n",
        "def g(items):\n    self.state = len(items)\n    db.execute('DELETE FROM orders')\n",
        "class Svc:\n    def handle(self, token):\n        validate_token(token)\n",
    ]
    ts_seeds = [
        "export async function submit(x: number = 1) { if (!isAdmin) throw new Error('deny'); return x; }",
        "export const check = (a: string) => { if (a.length >= 10) return true; return false; };",
    ]
    secret_seeds = [
        "api_key = 'sk_test_abcdef123456'",
        "Authorization: Bearer tok_9876543210",
        "ghp_1234567890abcdef1234567890",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIE...\n-----END RSA PRIVATE KEY-----",
    ]
    failures: list[dict[str, Any]] = []
    for i in range(n):
        old_py = _mutate_text(rng, py_seeds)
        new_py = _mutate_text(rng, py_seeds)
        try:
            classify_python_behavior(old_py, new_py, qualname="f", old_line=1, new_line=1)
        except Exception as exc:
            failures.append({"target": "behavior:py", "iter": i, "error": repr(exc)})
        old_ts = _mutate_text(rng, ts_seeds)
        new_ts = _mutate_text(rng, ts_seeds)
        try:
            classify_text_slice_behavior(old_ts, new_ts, old_start=1, old_end=4, new_start=1, new_end=4)
        except Exception as exc:
            failures.append({"target": "behavior:ts", "iter": i, "error": repr(exc)})
        raw_secret = _mutate_text(rng, secret_seeds)
        try:
            redact_secrets(raw_secret)
        except Exception as exc:
            failures.append({"target": "redact", "iter": i, "error": repr(exc)})
    # Also test cyclic $ref resilience in OpenAPI
    cyclic_openapi = json.dumps({
        "openapi": "3.0.3",
        "components": {"schemas": {"Node": {"type": "object", "properties": {"next": {"$ref": "#/components/schemas/Node"}}, "required": ["next"]}}},
        "paths": {"/n": {"post": {"requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Node"}}}}, "responses": {"200": {"description": "ok"}}}}},
    })
    try:
        ops = parse_openapi(cyclic_openapi)
        diff_openapi(ops, {})
    except Exception as exc:
        failures.append({"target": "openapi:cyclic_ref", "iter": 0, "error": repr(exc)})
    return failures


def fuzz_evidence_and_governance(rng: random.Random, n: int) -> list[dict[str, Any]]:
    ev_seeds = [
        '{"schema_version":1,"records":[{"kind":"coverage","file":"a.py","lines":[1,2]}]}',
        '{"resourceSpans":[{"scopeSpans":[{"spans":[{"spanId":"1","name":"s"}]}]}]}',
        'SF:a.py\nFN:1,f\nFNDA:1,f\nDA:1,1\nend_of_record\n',
        '{"files":{"a.py":{"executed_lines":[1]}}}',
        '{"dependencies":[{"caller":"a","callee":"b"}]}',
    ]
    ws_seeds = [
        '{"schema_version":1,"name":"w","repositories":[{"id":"a","path":"a"}]}',
        '{"schema_version":1,"repositories":[{"id":"x","path":"../etc"}]}',
    ]
    arch_seeds = [
        '{"schema_version":1,"layers":[{"name":"a","module_prefix":"app"}],"rules":[{"type":"no_cycles"}]}',
        '{"schema_version":1,"rules":[{"type":"bad"}]}',
    ]
    failures: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(n):
            raw_ev = _mutate_text(rng, ev_seeds)
            try:
                parse_evidence_text(raw_ev, tmp)
            except EvidenceError:
                pass
            except Exception as exc:
                failures.append({"target": "evidence", "iter": i, "error": repr(exc)})

            raw_ws = _mutate_text(rng, ws_seeds)
            try:
                parse_workspace_manifest(json.loads(raw_ws), tmp, os.path.join(tmp, ".butterfly-workspace.json"))
            except (ConfigError, json.JSONDecodeError, ValueError, TypeError):
                pass
            except Exception as exc:
                failures.append({"target": "workspace", "iter": i, "error": repr(exc)})

            raw_arch = _mutate_text(rng, arch_seeds)
            try:
                parse_architecture_spec(json.loads(raw_arch))
            except (ConfigError, json.JSONDecodeError, ValueError, TypeError):
                pass
            except Exception as exc:
                failures.append({"target": "architecture", "iter": i, "error": repr(exc)})
    return failures


def fuzz_cache_and_ts_protocol(rng: random.Random, n: int) -> list[dict[str, Any]]:
    from butterfly.services import parse_services_manifest
    from butterfly.store import FactCache
    from butterfly.tsadapter import _parse_tsconfig_from_snapshot, _strip_jsonc

    failures: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="butterfly-fuzz-cache-") as td:
        tmp = Path(td)
        for i in range(n):
            raw_jsonc = _mutate_text(rng, ['{"compilerOptions":{"baseUrl":"./src","paths":{"@/*":["src/*"]}}}', "// c\n/* m */ {}"])
            try:
                _strip_jsonc(raw_jsonc)
                snap_fake = type("_Snap", (), {"files": {"tsconfig.json": raw_jsonc.encode("utf-8", errors="replace")}})()
                _parse_tsconfig_from_snapshot(snap_fake)
            except Exception as exc:
                failures.append({"target": "ts_tsconfig", "iter": i, "error": repr(exc)})

            svc_raw = _mutate_text(rng, ['{"services":[{"name":"api","roots":["api"]}]}', '{"services":[]}'])
            try:
                parse_services_manifest(json.loads(svc_raw))
            except (ConfigError, json.JSONDecodeError, ValueError, TypeError):
                pass
            except Exception as exc:
                failures.append({"target": "services_manifest", "iter": i, "error": repr(exc)})

            # Corrupt SQLite cache file recovery check
            cdir = tmp / f"c_{i % 4}"
            cdir.mkdir(exist_ok=True)
            c = FactCache(str(cdir), config_fingerprint="fuzzfp")
            c_path = Path(c.path)
            c.close()
            if i % 3 == 0:
                c_path.write_bytes(os.urandom(64))
            reopened = FactCache(str(cdir), config_fingerprint="fuzzfp")
            reopened.close()
    return failures


def run_fuzz(
    iterations: int = 400,
    seed: int = 20261127,
    *,
    minutes: float = 0.0,
    corpus_dir: str | None = None,
) -> dict[str, Any]:
    import tracemalloc

    tracemalloc.start()
    t0 = time.perf_counter()
    deadline = t0 + max(0.0, minutes * 60.0) if minutes > 0 else 0.0
    all_failures: list[dict[str, Any]] = []
    exec_counts: dict[str, int] = {}
    round_idx = 0

    while True:
        rng = random.Random(seed + round_idx)
        targets = [
            ("pyextract", fuzz_pyextract, iterations),
            ("contracts", fuzz_contracts, iterations),
            ("patches", fuzz_patches, iterations),
            ("config_policy", fuzz_config_policy, max(1, iterations // 2)),
            ("report", fuzz_report, max(1, iterations // 2)),
            ("behavior_secrets", fuzz_behavior_and_secrets, max(1, iterations // 2)),
            ("evidence_workspace_arch", fuzz_evidence_and_governance, max(1, iterations // 2)),
            ("cache_ts_protocol", fuzz_cache_and_ts_protocol, max(1, iterations // 4)),
        ]
        for name, fn, count in targets:
            f = fn(rng, count)
            exec_counts[name] = exec_counts.get(name, 0) + count
            all_failures.extend(f)
            if deadline and time.perf_counter() >= deadline:
                break
        round_idx += 1
        if not deadline or time.perf_counter() >= deadline or all_failures:
            break

    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    if corpus_dir and all_failures:
        cpath = Path(corpus_dir)
        cpath.mkdir(parents=True, exist_ok=True)
        (cpath / f"crash_seed_{seed}.json").write_text(
            json.dumps(all_failures[:20], indent=2), encoding="utf-8"
        )
    elapsed = time.perf_counter() - t0
    return {
        "seed": seed,
        "rounds": round_idx,
        "duration_s": round(elapsed, 3),
        "executions": exec_counts,
        "total_executions": sum(exec_counts.values()),
        "failures": len(all_failures),
        "peak_traced_mb": round(peak_mem / (1024 * 1024), 2),
        "failure_samples": all_failures[:20],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Butterfly Phase 8 stdlib hostile-input fuzzer")
    parser.add_argument("--iterations", type=int, default=400)
    parser.add_argument("--seed", type=int, default=20261127)
    parser.add_argument("--minutes", type=float, default=0.0, help="Run continuous fuzzing rounds until duration expires")
    parser.add_argument("--corpus-dir", default="", help="Directory to persist crash reproducers if any fail")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = run_fuzz(
        args.iterations,
        args.seed,
        minutes=args.minutes,
        corpus_dir=args.corpus_dir or None,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"Fuzz campaign: {report['total_executions']} executions in {report['duration_s']}s "
            f"(rounds={report['rounds']}, seed={report['seed']}, peak={report['peak_traced_mb']}MB) | "
            f"failures={report['failures']}"
        )
        print("  Executions per target:", report["executions"])
        for sample in report["failure_samples"]:
            print("  FAILURE:", sample)
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
