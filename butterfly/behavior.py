"""Deterministic behavioral semantic classification for modified code entities.

Classifies *how* a function or method changed between two snapshots without
executing code: comparison/boundary shifts, return contract shifts, exception
changes, predicates, validation guards, parameter defaults, state mutations,
I/O side effects, and auth checks.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Iterable

_SIDE_EFFECT_CALLS = frozenset({
    "execute", "executemany", "executescript", "commit", "rollback",
    "publish", "emit", "send_event", "dispatch", "produce",
    "fetch", "get", "post", "put", "patch", "delete", "request",
    "open", "write", "remove", "unlink", "getenv",
})
_SIDE_EFFECT_ROOTS = frozenset({
    "requests", "httpx", "axios", "bus", "eventBus", "events", "emitter",
    "cursor", "db", "session", "os", "subprocess",
})
_AUTH_KEYWORDS = (
    "auth", "token", "role", "perm", "permission", "admin", "scope",
    "credential", "jwt", "session", "verify", "authorize", "forbidden",
)
_VALIDATION_NAMES = ("validate", "check", "verify", "ensure", "sanitize", "parse")


@dataclass
class BehavioralDiff:
    signals: list[str] = field(default_factory=list)
    boundary_suggestions: list[str] = field(default_factory=list)


def _node_by_qualname_and_line(tree: ast.AST, qualname: str, lineno: int) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    short = qualname.rsplit(".", 1)[-1]
    best: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    best_dist = 10**9
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == short:
            dist = abs(node.lineno - lineno)
            if dist < best_dist:
                best = node
                best_dist = dist
    return best


def _extract_python_signature_aspects(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, object]:
    defaults = [ast.dump(d) for d in fn.args.defaults]
    kw_defaults = [ast.dump(d) if d is not None else "REQUIRED" for d in fn.args.kw_defaults]

    comparisons: list[tuple[str, str, str]] = []
    returns: list[str] = []
    raises: list[str] = []
    predicates: list[str] = []
    validations: list[str] = []
    mutations: list[str] = []
    side_effects: list[str] = []
    auth_markers: list[str] = []

    for node in ast.walk(fn):
        if isinstance(node, ast.Compare):
            left = ast.unparse(node.left) if hasattr(ast, "unparse") else ast.dump(node.left)
            for op, comp in zip(node.ops, node.comparators):
                right = ast.unparse(comp) if hasattr(ast, "unparse") else ast.dump(comp)
                comparisons.append((type(op).__name__, left, right))
                joined = f"{left} {right}".lower()
                if any(k in joined for k in _AUTH_KEYWORDS):
                    auth_markers.append(f"cmp:{type(op).__name__}:{joined}")
        elif isinstance(node, ast.Return):
            val = ast.dump(node.value) if node.value is not None else "None"
            returns.append(val)
        elif isinstance(node, ast.Raise):
            exc_txt = ast.unparse(node.exc) if node.exc is not None and hasattr(ast, "unparse") else "reraise"
            raises.append(exc_txt)
        elif isinstance(node, ast.ExceptHandler):
            tp = ast.unparse(node.type) if node.type is not None and hasattr(ast, "unparse") else "Any"
            raises.append(f"except:{tp}")
        elif isinstance(node, (ast.If, ast.While)):
            test_txt = ast.unparse(node.test) if hasattr(ast, "unparse") else ast.dump(node.test)
            predicates.append(test_txt)
            if any(k in test_txt.lower() for k in _AUTH_KEYWORDS):
                auth_markers.append(f"guard:{test_txt}")
        elif isinstance(node, ast.Assert):
            validations.append(ast.dump(node.test))
        elif isinstance(node, ast.AugAssign):
            target = ast.unparse(node.target) if hasattr(ast, "unparse") else ast.dump(node.target)
            mutations.append(f"aug:{target}:{type(node.op).__name__}")
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, (ast.Attribute, ast.Subscript)):
                    mutations.append(f"assign:{ast.dump(t)}")
        elif isinstance(node, ast.Call):
            func_txt = ast.unparse(node.func) if hasattr(ast, "unparse") else ""
            leaf = func_txt.rsplit(".", 1)[-1].lower()
            root = func_txt.split(".", 1)[0]
            if any(v in leaf for v in _VALIDATION_NAMES):
                validations.append(func_txt)
            if any(k in func_txt.lower() for k in _AUTH_KEYWORDS):
                auth_markers.append(f"call:{func_txt}")
            if root in _SIDE_EFFECT_ROOTS or leaf in _SIDE_EFFECT_CALLS:
                side_effects.append(func_txt)
            if leaf in ("append", "extend", "pop", "update", "clear", "remove", "setdefault"):
                mutations.append(f"call:{func_txt}")

    return {
        "defaults": defaults + kw_defaults,
        "comparisons": comparisons,
        "returns": returns,
        "raises": raises,
        "predicates": predicates,
        "validations": validations,
        "mutations": mutations,
        "side_effects": side_effects,
        "auth_markers": auth_markers,
    }


def _op_symbol(op_name: str) -> str:
    return {
        "Gt": ">",
        "GtE": ">=",
        "Lt": "<",
        "LtE": "<=",
        "Eq": "==",
        "NotEq": "!=",
        "In": "in",
        "NotIn": "not in",
        "Is": "is",
        "IsNot": "is not",
    }.get(op_name, op_name)


def classify_python_behavior(
    old_text: str,
    new_text: str,
    *,
    qualname: str,
    old_line: int,
    new_line: int,
) -> BehavioralDiff:
    """Compare a Python function/method AST across snapshots for behavioral changes."""
    if not old_text or not new_text:
        return BehavioralDiff()
    try:
        old_tree = ast.parse(old_text)
        new_tree = ast.parse(new_text)
        old_fn = _node_by_qualname_and_line(old_tree, qualname, old_line)
        new_fn = _node_by_qualname_and_line(new_tree, qualname, new_line)
        if old_fn is None or new_fn is None:
            return BehavioralDiff()
        a = _extract_python_signature_aspects(old_fn)
        b = _extract_python_signature_aspects(new_fn)
    except (SyntaxError, RecursionError, MemoryError, ValueError):
        return BehavioralDiff()
    signals: list[str] = []
    suggestions: list[str] = []

    if a["comparisons"] != b["comparisons"]:
        signals.append("boundary_condition_changed")
        old_cmps = list(a["comparisons"])  # type: ignore[arg-type]
        new_cmps = list(b["comparisons"])  # type: ignore[arg-type]
        for idx, new_c in enumerate(new_cmps):
            old_c = old_cmps[idx] if idx < len(old_cmps) else None
            if old_c != new_c:
                suggestions.append(
                    f"Verify boundary cases around '{new_c[1]} {_op_symbol(new_c[0])} {new_c[2]}'"
                    + (
                        f" (previously '{old_c[1]} {_op_symbol(old_c[0])} {old_c[2]}')"
                        if old_c
                        else ""
                    )
                )
    if a["defaults"] != b["defaults"]:
        signals.append("default_argument_changed")
    if a["returns"] != b["returns"]:
        signals.append("return_contract_changed")
    if a["raises"] != b["raises"]:
        signals.append("exception_behavior_changed")
    if a["predicates"] != b["predicates"]:
        signals.append("predicate_changed")
    if a["validations"] != b["validations"]:
        signals.append("validation_logic_changed")
    if a["mutations"] != b["mutations"]:
        signals.append("state_mutation_changed")
    if a["side_effects"] != b["side_effects"]:
        signals.append("side_effect_changed")
    if a["auth_markers"] != b["auth_markers"]:
        signals.append("auth_check_changed")

    return BehavioralDiff(
        signals=sorted(set(signals)),
        boundary_suggestions=suggestions[:5],
    )


_TS_CMP_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_.]*)\s*(>=|<=|===|!==|==|!=|>|<)\s*([A-Za-z0-9_.']+)")


def classify_text_slice_behavior(
    old_text: str,
    new_text: str,
    *,
    old_start: int,
    old_end: int,
    new_start: int,
    new_end: int,
) -> BehavioralDiff:
    """Deterministic behavioral classification for non-Python function/method slices (TS/JS)."""
    if not old_text or not new_text or old_start <= 0 or new_start <= 0:
        return BehavioralDiff()
    old_lines = old_text.splitlines()[max(0, old_start - 1): max(old_start, old_end)]
    new_lines = new_text.splitlines()[max(0, new_start - 1): max(new_start, new_end)]
    old_src = "\n".join(old_lines)
    new_src = "\n".join(new_lines)
    if old_src == new_src:
        return BehavioralDiff()

    signals: list[str] = []
    suggestions: list[str] = []

    old_cmps = _TS_CMP_RE.findall(old_src)
    new_cmps = _TS_CMP_RE.findall(new_src)
    if old_cmps != new_cmps:
        signals.append("boundary_condition_changed")
        for idx, (lhs, op, rhs) in enumerate(new_cmps[:3]):
            old_item = old_cmps[idx] if idx < len(old_cmps) else None
            if old_item != (lhs, op, rhs):
                suggestions.append(f"Verify boundary cases around '{lhs} {op} {rhs}'")

    if re.findall(r"\breturn\b[^;\n]*", old_src) != re.findall(r"\breturn\b[^;\n]*", new_src):
        signals.append("return_contract_changed")
    if re.findall(r"\b(?:throw|catch)\b[^\n{]*", old_src) != re.findall(r"\b(?:throw|catch)\b[^\n{]*", new_src):
        signals.append("exception_behavior_changed")
    if re.findall(r"\bif\s*\([^)]*\)", old_src) != re.findall(r"\bif\s*\([^)]*\)", new_src):
        signals.append("predicate_changed")
    if re.findall(r"\b(?:fetch|axios|publish|emit|execute)\b", old_src) != re.findall(r"\b(?:fetch|axios|publish|emit|execute)\b", new_src):
        signals.append("side_effect_changed")
    if any(k in old_src.lower() or k in new_src.lower() for k in _AUTH_KEYWORDS):
        old_auth = [l.strip() for l in old_lines if any(k in l.lower() for k in _AUTH_KEYWORDS)]
        new_auth = [l.strip() for l in new_lines if any(k in l.lower() for k in _AUTH_KEYWORDS)]
        if old_auth != new_auth:
            signals.append("auth_check_changed")

    return BehavioralDiff(
        signals=sorted(set(signals)),
        boundary_suggestions=suggestions[:5],
    )

