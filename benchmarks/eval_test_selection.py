"""Empirical Regression Test Selection Evaluation (Mission 5 Phase 14).

Evaluates Butterfly's conservative test selection (`tests` / `testimpact.py`)
across controlled code, shared-config, and dynamic-test-dependency scenarios:
  - Direct vs transitive test selection precision/recall against known impact paths.
  - Full-suite safety fallback when shared infrastructure files (`pyproject.toml`,
    `conftest.py`) or blocking dynamic constructs are involved.
  - Test reduction ratio on localized changes.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from butterfly import engine


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Eval")
    _git(repo, "config", "user.email", "eval@example.com")


def evaluate_test_selection() -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    t0 = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="butterfly-testsel-") as td:
        base = Path(td)

        # Build a realistic 6-module, 5-test repository
        repo = base / "shop"
        _init_repo(repo)
        (repo / "app").mkdir()
        (repo / "tests").mkdir()
        (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
        (repo / "app" / "pricing.py").write_text("def tax(x: int) -> int:\n    return x // 10\n", encoding="utf-8")
        (repo / "app" / "cart.py").write_text("from app.pricing import tax\ndef total(x: int) -> int:\n    return x + tax(x)\n", encoding="utf-8")
        (repo / "app" / "shipping.py").write_text("def fee(w: int) -> int:\n    return w * 2\n", encoding="utf-8")
        (repo / "app" / "auth.py").write_text("def check(tok: str) -> bool:\n    return bool(tok)\n", encoding="utf-8")
        (repo / "pyproject.toml").write_text('[project]\nname = "shop"\n', encoding="utf-8")

        (repo / "tests" / "test_pricing.py").write_text("from app.pricing import tax\ndef test_tax(): assert tax(10) == 1\n", encoding="utf-8")
        (repo / "tests" / "test_cart.py").write_text("from app.cart import total\ndef test_total(): assert total(10) == 11\n", encoding="utf-8")
        (repo / "tests" / "test_shipping.py").write_text("from app.shipping import fee\ndef test_fee(): assert fee(2) == 4\n", encoding="utf-8")
        (repo / "tests" / "test_auth.py").write_text("from app.auth import check\ndef test_check(): assert check('ok')\n", encoding="utf-8")
        (repo / "tests" / "test_smoke.py").write_text("def test_smoke(): assert True\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", "base")

        # Scenario 1: Leaf pricing change -> should select BOTH test_pricing (direct) and test_cart (transitive), excluding unrelated 3 tests!
        (repo / "app" / "pricing.py").write_text("def tax(x: int, rate: int = 10) -> int:\n    return (x * rate) // 100\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", "s1 pricing")
        r1 = engine.analyze_repository(str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False)
        t1 = r1.document["tests"]
        sel1 = {item["path"] for item in t1["selected"]}
        exp1 = {"tests/test_pricing.py", "tests/test_cart.py"}
        results.append({
            "scenario": "localized_leaf_change",
            "expected_tests": sorted(exp1),
            "selected_tests": sorted(sel1),
            "recall": round(len(sel1 & exp1) / len(exp1), 4),
            "precision": round(len(sel1 & exp1) / max(1, len(sel1)), 4),
            "full_suite_required": t1["full_suite_required"],
            "reduction_pct": round((1 - len(sel1) / 5) * 100, 1),
            "safe": (exp1 <= sel1) and not t1["full_suite_required"],
        })

        # Scenario 2: Shared infrastructure file (`pyproject.toml`) changed -> MUST require full suite!
        (repo / "pyproject.toml").write_text('[project]\nname = "shop"\nversion = "0.2.0"\n', encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", "s2 pyproject")
        r2 = engine.analyze_repository(str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False)
        t2 = r2.document["tests"]
        results.append({
            "scenario": "shared_infra_pyproject_change",
            "expected_tests": ["FULL_SUITE"],
            "selected_tests": [item["path"] for item in t2["selected"]],
            "recall": 1.0 if t2["full_suite_required"] else 0.0,
            "precision": 1.0,
            "full_suite_required": t2["full_suite_required"],
            "reduction_pct": 0.0,
            "safe": bool(t2["full_suite_required"]),
        })

        # Scenario 3: Unrelated shipping change + dynamic test dependency -> dynamic test triggers full-suite safety fallback
        (repo / "tests" / "test_dynamic.py").write_text(
            "import importlib\ndef test_dyn():\n    m = importlib.import_module('app.shipping')\n    return m\n",
            encoding="utf-8",
        )
        (repo / "app" / "shipping.py").write_text("def fee(w: int, flat: int = 1) -> int:\n    return w * 2 + flat\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", "s3 dynamic import")
        r3 = engine.analyze_repository(str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False)
        t3 = r3.document["tests"]
        results.append({
            "scenario": "dynamic_import_safety_fallback",
            "expected_tests": ["FULL_SUITE"],
            "selected_tests": sorted({item["path"] for item in t3["selected"]}),
            "recall": 1.0 if t3["full_suite_required"] else 0.0,
            "precision": 1.0,
            "full_suite_required": t3["full_suite_required"],
            "reduction_pct": 0.0,
            "safe": bool(t3["full_suite_required"]),
        })

    dt = round(time.perf_counter() - t0, 3)
    return {
        "duration_s": dt,
        "scenarios": results,
        "all_safe": all(r["safe"] for r in results),
        "mean_recall": round(sum(r["recall"] for r in results) / len(results), 4),
        "mean_precision": round(sum(r["precision"] for r in results) / len(results), 4),
    }


def main() -> int:
    doc = evaluate_test_selection()
    print(json.dumps(doc, indent=2))
    return 0 if doc["all_safe"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
