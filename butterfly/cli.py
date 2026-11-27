"""Butterfly CLI.

Design rules:
* structured results go to stdout, diagnostics to stderr;
* machine-readable formats contain no colour and no progress output;
* every failure carries a stable error code and an actionable hint;
* commands exist only because they are implemented.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Sequence

from . import __version__
from . import gitutil
from .config import CONFIG_DIR, WORKFLOWS_FILE, Config, load_config, write_default_config
from .errors import ButterflyError, ConfigError, UsageError
from . import engine
from .model import Graph
from .policy import DEFAULT_POLICY, write_default_policy
from .report import render
from .semdiff import compute_changes
from .simulate import parse_patch
from .source import fs_snapshot, git_snapshot
from .store import clear as clear_cache
from .store import cache_status
from .uncertainty import coverage_report
from .util import sanitize, to_posix

EXIT_OK = 0
EXIT_POLICY = 1
EXIT_USAGE = 2
EXIT_INTERNAL = 3
EXIT_INCOMPLETE = 4

FORMATS = ("human", "json", "markdown", "sarif")


def _add_output_options(parser: argparse.ArgumentParser, formats: Sequence[str] = FORMATS) -> None:
    parser.add_argument("--format", choices=list(formats), default="human",
                        help="output format (human by default)")
    parser.add_argument("--output", metavar="PATH", default=None,
                        help="write the report to PATH instead of stdout")


def _add_comparison_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--base", metavar="REV", default=None, help="base reference")
    parser.add_argument("--head", metavar="REV", default=None, help="head reference")
    parser.add_argument("--staged", action="store_true", help="compare HEAD with the index")
    parser.add_argument("--working-tree", dest="working_tree", action="store_true",
                        help="compare HEAD with the filesystem")
    parser.add_argument("--direct", action="store_true",
                        help="compare base and head directly instead of using the merge base")
    parser.add_argument("--no-cache", dest="no_cache", action="store_true",
                        help="ignore the analysis cache")
    parser.add_argument("--depth", type=int, default=None, help="maximum propagation depth")
    parser.add_argument("--max-findings", type=int, default=None,
                        help="maximum number of consequences to report")
    parser.add_argument("--scope", choices=["repository", "change"], default="repository",
                        help="uncertainty scope for policy/completeness gates (default: repository)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="butterfly",
        description="Butterfly - software change intelligence. "
                    "Small changes. Unseen consequences.",
    )
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    parser.add_argument("--path", default=None,
                        help="repository root (defaults to the current directory)")
    subparsers = parser.add_subparsers(dest="command")

    init = subparsers.add_parser("init", help="create Butterfly configuration in this repository")
    init.add_argument("--force", action="store_true", help="overwrite existing configuration")

    doctor = subparsers.add_parser("doctor", help="check the environment and configuration")
    _add_output_options(doctor, ("human", "json"))

    index = subparsers.add_parser("index", help="analyse the working tree and store the graph")
    index.add_argument("--no-cache", dest="no_cache", action="store_true")
    _add_output_options(index, ("human", "json"))

    status = subparsers.add_parser("status", help="show index, cache and last-analysis state")
    _add_output_options(status, ("human", "json"))

    analyze = subparsers.add_parser("analyze", help="analyse a change and report consequences")
    _add_comparison_options(analyze)
    _add_output_options(analyze)
    analyze.add_argument("--require-complete", action="store_true",
                         help="exit 4 when analysis is incomplete")

    diff = subparsers.add_parser("diff", help="list semantic changes only")
    _add_comparison_options(diff)
    _add_output_options(diff, ("human", "json", "markdown"))

    impact = subparsers.add_parser("impact", help="show dependents of a symbol or file")
    impact.add_argument("--symbol", default=None, help="symbol name, qualname or node id")
    impact.add_argument("--file", default=None, help="repository-relative file path")
    impact.add_argument("--limit", type=int, default=40)
    _add_output_options(impact, ("human", "json"))

    explain = subparsers.add_parser("explain", help="explain one finding from the last analysis")
    explain.add_argument("impact_id", help="finding identifier, e.g. IMPACT-0007")
    _add_output_options(explain, ("human", "json"))

    slice_cmd = subparsers.add_parser(
        "slice", help="extract bounded evidence slice for one saved finding"
    )
    slice_cmd.add_argument("impact_id", help="finding identifier, e.g. IMPACT-0007")
    slice_cmd.add_argument(
        "--include-source",
        action="store_true",
        help="include bounded secret-redacted local source snippets around evidence locations",
    )
    slice_cmd.add_argument(
        "--context-lines",
        type=int,
        default=4,
        help="number of source lines before/after each evidence line (0-12)",
    )
    _add_output_options(slice_cmd, ("human", "json"))

    graph = subparsers.add_parser("graph", help="export the dependency graph")
    graph.add_argument("--format", choices=["dot", "json"], default="dot")
    graph.add_argument("--limit", type=int, default=5000, help="maximum nodes to export")
    graph.add_argument("--output", metavar="PATH", default=None)
    graph.add_argument("--no-cache", dest="no_cache", action="store_true")

    coverage = subparsers.add_parser("coverage", help="show analysis coverage metrics")
    _add_output_options(coverage, ("human", "json"))
    coverage.add_argument("--no-cache", dest="no_cache", action="store_true")

    tests = subparsers.add_parser("tests", help="produce a test selection plan")
    _add_comparison_options(tests)
    _add_output_options(tests, ("human", "json"))

    simulate = subparsers.add_parser("simulate", help="analyse a hypothetical change")
    simulate.add_argument("--remove", metavar="SYMBOL", default=None,
                          help="hypothetically remove one entity")
    simulate.add_argument("--patch", metavar="FILE", default=None,
                          help="unified diff to apply to an in-memory overlay")
    simulate.add_argument("--base", metavar="REV", default=None)
    simulate.add_argument("--compare-with", metavar="FILE", default=None,
                          help="second patch: report consequences unique to each patch")
    _add_output_options(simulate, ("human", "json"))

    compare = subparsers.add_parser("compare", help="compare consequences of two patches")
    compare.add_argument("--left", metavar="FILE", required=True)
    compare.add_argument("--right", metavar="FILE", required=True)
    compare.add_argument("--base", metavar="REV", default=None)
    _add_output_options(compare, ("human", "json"))

    policy = subparsers.add_parser("policy", help="evaluate policy")
    policy_sub = policy.add_subparsers(dest="policy_command")
    policy_check = policy_sub.add_parser("check", help="evaluate policy for a comparison")
    _add_comparison_options(policy_check)
    _add_output_options(policy_check, ("human", "json"))
    policy_check.add_argument("--strict", action="store_true")
    policy_check.add_argument("--strict-warn", dest="strict_warn", action="store_true",
                              help="treat policy warnings as failures")

    check = subparsers.add_parser("check", help="analyse and evaluate policy (CI entry point)")
    _add_comparison_options(check)
    _add_output_options(check, ("human", "json", "markdown"))
    check.add_argument("--strict", action="store_true",
                       help="treat incomplete analysis as a blocking decision")
    check.add_argument("--strict-warn", dest="strict_warn", action="store_true",
                       help="treat policy warnings as failures")

    report = subparsers.add_parser("report", help="re-render the last analysis")
    _add_output_options(report, ("human", "json", "markdown", "sarif"))

    cache = subparsers.add_parser("cache", help="inspect or clear the analysis cache")
    cache_sub = cache.add_subparsers(dest="cache_command")
    cache_status = cache_sub.add_parser("status")
    _add_output_options(cache_status, ("human", "json"))
    cache_clear = cache_sub.add_parser("clear")
    _add_output_options(cache_clear, ("human", "json"))

    backend = subparsers.add_parser("backend", help="inspect optional language backend availability")
    backend_sub = backend.add_subparsers(dest="backend_command")
    backend_doc = backend_sub.add_parser("doctor", help="check optional backend readiness")
    backend_doc.add_argument("language", nargs="?", default=None, help="optional language name (e.g. typescript)")
    _add_output_options(backend_doc, ("human", "json"))
    backend_stat = backend_sub.add_parser("status", help="list registered adapters and backend readiness")
    _add_output_options(backend_stat, ("human", "json"))

    ev = subparsers.add_parser("evidence", help="import, validate, and inspect runtime/coverage evidence")
    ev_sub = ev.add_subparsers(dest="evidence_command")
    for op in ("import", "validate"):
        p_ev = ev_sub.add_parser(op, help=f"{op} a runtime or coverage evidence artifact")
        p_ev.add_argument("file", help="path to JSON or LCOV evidence file")
        p_ev.add_argument(
            "--type",
            dest="evidence_type",
            choices=["auto", "native", "otel", "coverage-json", "lcov", "istanbul", "service-deps"],
            default="auto",
        )
        p_ev.add_argument("--git-sha", default=None, help="commit SHA the telemetry matches")
        p_ev.add_argument("--label", default=None, help="human label for the artifact")
        p_ev.add_argument("--source-id", default=None, help="explicit artifact id")
        _add_output_options(p_ev, ("human", "json"))
    ev_list = ev_sub.add_parser("list", help="list imported evidence artifacts")
    _add_output_options(ev_list, ("human", "json"))
    ev_status = ev_sub.add_parser("status", help="classify evidence snapshot compatibility")
    _add_output_options(ev_status, ("human", "json"))
    ev_inspect = ev_sub.add_parser("inspect", help="inspect one imported evidence artifact")
    ev_inspect.add_argument("evidence_id", help="evidence artifact id (e.g. ev-...)")
    _add_output_options(ev_inspect, ("human", "json"))
    ev_clear = ev_sub.add_parser("clear", help="remove imported evidence artifacts")
    _add_output_options(ev_clear, ("human", "json"))

    ws = subparsers.add_parser("workspace", help="federate and analyse multi-repository workspaces")
    ws_sub = ws.add_subparsers(dest="workspace_command")
    ws_init = ws_sub.add_parser("init", help="create a .butterfly-workspace.json manifest")
    ws_init.add_argument("--repos", nargs="*", default=None, help="optional relative repo directories")
    ws_init.add_argument("--force", action="store_true", help="overwrite existing workspace manifest")
    _add_output_options(ws_init, ("human", "json"))
    for op in ("validate", "status", "index"):
        p_ws = ws_sub.add_parser(op, help=f"{op} workspace repositories")
        p_ws.add_argument("--manifest", default=None, help="path to workspace manifest")
        if op == "index":
            p_ws.add_argument("--no-cache", dest="no_cache", action="store_true")
        _add_output_options(p_ws, ("human", "json"))
    ws_an = ws_sub.add_parser("analyze", help="analyse cross-repository change impact")
    ws_an.add_argument("--manifest", default=None, help="path to workspace manifest")
    _add_comparison_options(ws_an)
    _add_output_options(ws_an, ("human", "json"))
    ws_an.add_argument("--require-complete", "--strict", dest="require_complete", action="store_true",
                       help="exit 4 when workspace analysis is incomplete (PARTIAL)")
    ws_gr = ws_sub.add_parser("graph", help="export federated workspace graph")
    ws_gr.add_argument("--manifest", default=None, help="path to workspace manifest")
    ws_gr.add_argument("--format", choices=["json", "dot"], default="json")
    ws_gr.add_argument("--limit", type=int, default=5000)
    ws_gr.add_argument("--output", metavar="PATH", default=None)

    arch = subparsers.add_parser("architecture", help="evaluate declarative architectural rules and cycles")
    arch_sub = arch.add_subparsers(dest="arch_command")
    for op in ("check", "diff", "report", "cycles"):
        p_ar = arch_sub.add_parser(op, help=f"run architecture {op}")
        _add_comparison_options(p_ar)
        _add_output_options(p_ar, ("human", "json"))
        if op == "check":
            p_ar.add_argument("--strict", action="store_true", help="fail on incomplete analysis or warnings")
    arch_exp = arch_sub.add_parser("explain", help="explain one architecture violation by id")
    arch_exp.add_argument("violation_id", help="ARCH-... violation id")
    _add_comparison_options(arch_exp)
    _add_output_options(arch_exp, ("human", "json"))

    hist = subparsers.add_parser("history", help="inspect historical changes for a symbol")
    hist.add_argument("--symbol", required=True, help="symbol name or qualname")
    hist.add_argument("--range", dest="rev_range", default="HEAD", help="git ref or A..B range")
    hist.add_argument("--limit", type=int, default=15)
    hist.add_argument("--no-cache", dest="no_cache", action="store_true")
    _add_output_options(hist, ("human", "json"))

    evol = subparsers.add_parser("evolution", help="analyze structural coupling and cycle trends over Git history")
    evol.add_argument("--from", dest="from_ref", default=None, help="start ref")
    evol.add_argument("--to", dest="to_ref", default="HEAD", help="end ref")
    evol.add_argument("--range", dest="rev_range", default=None, help="git ref or A..B range")
    evol.add_argument("--limit", type=int, default=15)
    evol.add_argument("--no-cache", dest="no_cache", action="store_true")
    _add_output_options(evol, ("human", "json"))

    subparsers.add_parser("version", help="print the version")
    return parser


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _root(args: argparse.Namespace) -> str:
    return os.path.abspath(args.path or os.getcwd())


def _mode(args: argparse.Namespace) -> str:
    if getattr(args, "staged", False):
        return "staged"
    if getattr(args, "working_tree", False):
        return "working-tree"
    if getattr(args, "base", None) or getattr(args, "head", None):
        if not (getattr(args, "base", None) and getattr(args, "head", None)):
            raise UsageError("--base and --head must be provided together")
        return "base-head"
    return "working-tree"


def _traversal(args: argparse.Namespace, config: Config):
    from .config import TraversalPolicy

    base = config.traversal
    changed = False
    policy = TraversalPolicy(
        max_depth=base.max_depth,
        max_nodes=base.max_nodes,
        max_findings=base.max_findings,
        max_paths=base.max_paths,
    )
    depth = getattr(args, "depth", None)
    if depth is not None:
        if depth < 1 or depth > 64:
            raise UsageError("--depth must be between 1 and 64")
        policy.max_depth = depth
        changed = True
    max_findings = getattr(args, "max_findings", None)
    if max_findings is not None:
        if max_findings < 1:
            raise UsageError("--max-findings must be positive")
        policy.max_findings = max_findings
        changed = True
    return policy if changed else None


def _run_analysis(root: str, args: argparse.Namespace) -> engine.AnalysisResult:
    config = load_config(root)
    return engine.analyze_repository(
        root,
        mode=_mode(args),
        base=getattr(args, "base", None),
        head=getattr(args, "head", None),
        direct=getattr(args, "direct", False),
        use_cache=not getattr(args, "no_cache", False),
        traversal=_traversal(args, config),
        scope=getattr(args, "scope", "repository"),
    )


def _emit(text: str, args: argparse.Namespace) -> None:
    output = getattr(args, "output", None)
    if output:
        directory = os.path.dirname(os.path.abspath(output))
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(output, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        print(f"wrote {output}", file=sys.stderr)
        return
    sys.stdout.write(text)
    sys.stdout.flush()


def _note(message: str) -> None:
    print(f"butterfly: {sanitize(message, 400)}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Command implementations
# ---------------------------------------------------------------------------


def cmd_init(args: argparse.Namespace) -> int:
    root = _root(args)
    config_path = write_default_config(root, overwrite=args.force)
    policy_path = write_default_policy(root, overwrite=args.force)
    directory = os.path.join(root, CONFIG_DIR)
    ignore_path = os.path.join(directory, ".gitignore")
    if not os.path.exists(ignore_path):
        with open(ignore_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("cache.sqlite3*\nindex.json\nlast-analysis.json\n")
    example = os.path.join(directory, "workflows.example.json")
    if not os.path.exists(example):
        with open(example, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(
                {
                    "schema_version": 1,
                    "workflows": [
                        {
                            "id": "example-workflow",
                            "name": "Example declared workflow",
                            "criticality": "high",
                            "members": ["function:app.api.checkout"],
                        }
                    ],
                },
                handle,
                indent=2,
            )
            handle.write("\n")
    print(f"configuration: {config_path}")
    print(f"policy:        {policy_path}")
    print(f"copy {os.path.basename(example)} to {WORKFLOWS_FILE} to declare workflows")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    root = _root(args)
    checks: list[dict[str, Any]] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"check": name, "status": status, "detail": detail})

    add("python", "ok", sys.version.split()[0])
    add("platform", "info", sys.platform)
    try:
        version = gitutil.run_git(root, ["--version"], check=False, timeout=20)
        add("git", "ok" if version.returncode == 0 else "fail",
            version.stdout.decode("utf-8", errors="replace").strip() or "unavailable")
    except ButterflyError as exc:
        add("git", "fail", exc.message)
    add("repository", "ok" if gitutil.is_repository(root) else "warn",
        "Git work tree detected" if gitutil.is_repository(root)
        else "not a Git repository; only 'index'/'graph'/'coverage' are available")
    try:
        config = load_config(root)
        add("configuration", "ok", config.source_path or "defaults (no config file)")
    except ConfigError as exc:
        add("configuration", "fail", exc.message)
        config = Config()
    try:
        engine.load_workflows(root)
        add("workflows", "ok", "manifest parsed")
    except ConfigError as exc:
        add("workflows", "fail", exc.message)
    try:
        status = cache_status(root, config_fingerprint=config.fingerprint())
        add("cache", "ok" if status.get("exists") else "warn",
            f"{status.get('entries', 0)} cached file fact(s)"
            if status.get("exists") else "no cache yet (created on first index)")
    except ButterflyError as exc:
        add("cache", "fail", exc.message)
    directory = os.path.join(root, CONFIG_DIR)
    writable = os.access(directory if os.path.isdir(directory) else root, os.W_OK)
    add("write access", "ok" if writable else "fail", directory)

    failures = [c for c in checks if c["status"] == "fail"]
    from .adapters import DEFAULT_ADAPTER_REGISTRY

    adapters_summary = DEFAULT_ADAPTER_REGISTRY.summary()
    if args.format == "json":
        _emit(json.dumps({"checks": checks, "adapters": adapters_summary, "ok": not failures}, indent=2) + "\n", args)
    else:
        for check in checks:
            print(f"[{check['status']:>4}] {check['check']:<14} {check['detail']}")
        print("")
        print("environment OK" if not failures else f"{len(failures)} failing check(s)")
    return EXIT_INTERNAL if failures else EXIT_OK


def cmd_index(args: argparse.Namespace) -> int:
    root = _root(args)
    result = engine.index_repository(root, use_cache=not args.no_cache)
    path = engine.save_index(root, result.build.graph, result.build.coverage)
    document = {
        "snapshot": result.snapshot.snapshot_id,
        "stats": result.build.graph.stats(),
        "files": dict(sorted(result.snapshot.stats.items())),
        "coverage": result.build.coverage,
        "index_path": to_posix(os.path.relpath(path, root)),
        "parse_errors": result.build.parse_errors,
        "diagnostics": result.build.diagnostics,
        "unresolved_total": len(result.build.unresolved),
    }
    if args.format == "json":
        _emit(json.dumps(document, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    stats = document["stats"]
    print("BUTTERFLY index")
    print(f"  snapshot            {document['snapshot']}")
    print(f"  files analysed      {document['files'].get('analyzed', 0)}")
    print(f"  nodes               {stats['nodes']}")
    print(f"  edges               {stats['edges']}")
    print(f"  unresolved          {document['unresolved_total']}")
    print(f"  parse errors        {len(document['parse_errors'])}")
    print(f"  index written       {document['index_path']}")
    return EXIT_OK


def cmd_status(args: argparse.Namespace) -> int:
    root = _root(args)
    config = load_config(root)
    cache_info = cache_status(root, config_fingerprint=config.fingerprint())
    index_doc = engine.load_index(root)
    analysis = engine.load_analysis(root)
    snapshot = None
    if gitutil.is_repository(root):
        try:
            snapshot = fs_snapshot(root, config).snapshot_id
        except ButterflyError:
            snapshot = None
    document = {
        "root": root,
        "configuration": config.source_path or "defaults",
        "cache": cache_info,
        "index": {
            "present": index_doc is not None,
            "snapshot": (index_doc or {}).get("snapshot"),
        },
        "last_analysis": {
            "present": analysis is not None,
            "status": (analysis or {}).get("status"),
            "verdict": ((analysis or {}).get("policy") or {}).get("verdict"),
            "mode": ((analysis or {}).get("comparison") or {}).get("mode"),
        },
    }
    if args.format == "json":
        _emit(json.dumps(document, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    print("BUTTERFLY status")
    print(f"  root             {document['root']}")
    print(f"  configuration    {document['configuration']}")
    print(f"  cache entries    {cache_info.get('entries', 0)}")
    print(f"  index            {'present' if document['index']['present'] else 'missing'}")
    print(f"  last analysis    {document['last_analysis']['status'] or 'none'}"
          f" ({document['last_analysis']['verdict'] or '-'})")
    return EXIT_OK


def cmd_analyze(args: argparse.Namespace) -> int:
    root = _root(args)
    result = _run_analysis(root, args)
    engine.save_analysis(root, result.document)
    _emit(render(result.document, args.format), args)
    scope = getattr(args, "scope", "repository")
    effective_status = (
        result.document["limitations"].get("scope", {}).get("change_status", result.document["status"])
        if scope == "change"
        else result.document["status"]
    )
    if args.require_complete and effective_status != "COMPLETE":
        _note("analysis is incomplete; refusing to report a complete result")
        return EXIT_INCOMPLETE
    return EXIT_OK


def cmd_diff(args: argparse.Namespace) -> int:
    root = _root(args)
    result = _run_analysis(root, args)
    change_set = result.document["change_set"]
    if args.format == "json":
        _emit(json.dumps(change_set, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    counts = change_set.get("counts", {})
    print("BUTTERFLY semantic diff")
    print(f"  changed entities  {counts.get('changed_entities', 0)}")
    print(f"  changes           {counts.get('changes', 0)}")
    print("")
    for change in change_set.get("changes", []):
        marker = "!" if change.get("potentially_breaking") else " "
        print(f"{marker} {change['category']:<28} {sanitize(change['qualname'], 60)}")
        print(f"    {sanitize(change['detail'], 140)}")
    for note in change_set.get("notes", []):
        print(f"note: {sanitize(note, 180)}")
    return EXIT_OK


def _load_graph(root: str, *, use_cache: bool = True) -> tuple[Graph, dict[str, Any]]:
    index_doc = engine.load_index(root)
    config = load_config(root)
    if index_doc is not None:
        try:
            graph = Graph.from_dict(index_doc["graph"])
            current = fs_snapshot(root, config)
            if current.snapshot_id == graph.snapshot_id:
                return graph, index_doc.get("coverage", {})
        except (KeyError, ValueError):
            pass
    result = engine.index_repository(root, use_cache=use_cache)
    return result.build.graph, result.build.coverage


def cmd_impact(args: argparse.Namespace) -> int:
    root = _root(args)
    if not args.symbol and not args.file:
        raise UsageError("impact requires --symbol or --file")
    graph, _coverage = _load_graph(root)
    if args.symbol:
        from .impact import neighbors

        document = neighbors(graph, args.symbol, limit=args.limit)
        if not document["matches"]:
            _note(f"no entity matches {args.symbol!r}")
            if args.format == "json":
                _emit(json.dumps(document, indent=2, sort_keys=True) + "\n", args)
            return EXIT_INCOMPLETE
    else:
        target = to_posix(args.file)
        nodes = [n for n in graph.nodes.values()
                 if n.location and to_posix(n.location.path) == target]
        dependents = []
        seen: set[tuple[str, str]] = set()
        for node in sorted(nodes, key=lambda n: n.id):
            for edge in graph.in_edges(node.id):
                if edge.kind.value in ("defines", "contains"):
                    continue
                key = (edge.src, edge.kind.value)
                if key in seen:
                    continue
                seen.add(key)
                source = graph.nodes.get(edge.src)
                dependents.append({
                    "node": source.qualname if source else edge.src,
                    "kind": edge.kind.value,
                    "location": edge.location.to_dict() if edge.location else None,
                })
        document = {
            "query": {"file": target},
            "entities": [n.id for n in nodes],
            "dependents": sorted(dependents, key=lambda d: (d["node"], d["kind"]))[: args.limit * 4],
            "truncated": len(dependents) > args.limit * 4,
            "note": "Static dependents only. Unresolved references may hide additional consumers.",
        }
    if args.format == "json":
        _emit(json.dumps(document, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    print("BUTTERFLY impact")
    if args.symbol:
        print(f"  query            {sanitize(str(document.get('resolved') or args.symbol), 80)}")
        print(f"  dependents       {len(document['dependents'])}")
        for item in document["dependents"]:
            location = item.get("location") or {}
            print(f"    {item['kind']:<14} {sanitize(item['node'], 60)}"
                  f"  ({location.get('path', '?')}:{location.get('line', 0)})")
        print(f"  dependencies     {len(document['dependencies'])}")
        for item in document["dependencies"]:
            print(f"    {item['kind']:<14} {sanitize(item['node'], 60)}")
    else:
        print(f"  file             {document['query']['file']}")
        print(f"  entities         {len(document['entities'])}")
        for item in document["dependents"]:
            print(f"    {item['kind']:<14} {sanitize(item['node'], 60)}")
    print("")
    print("note: static dependents only; unresolved references may hide consumers.")
    return EXIT_OK


def cmd_explain(args: argparse.Namespace) -> int:
    root = _root(args)
    document = engine.load_analysis(root)
    if document is None:
        raise UsageError(
            "no stored analysis",
            hint="run 'butterfly analyze' first (results are stored in .butterfly/last-analysis.json)",
        )
    findings = document.get("impact", {}).get("findings", [])
    match = next((f for f in findings if f.get("impact_id") == args.impact_id), None)
    if match is None:
        raise UsageError(
            f"no finding with id {args.impact_id}",
            hint="ids are printed by 'butterfly analyze' and are stable for identical inputs",
        )
    if args.format == "json":
        _emit(json.dumps(match, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    change = match.get("change", {})
    affected = match.get("affected", {})
    evidence = match.get("evidence", {})
    print(f"BUTTERFLY explanation {match.get('impact_id')}")
    print(f"  consequence      {match.get('consequence')} ({match.get('confidence')})")
    print(f"  severity         {match.get('severity')}")
    print(f"  rule             {match.get('rule')}")
    print(f"  changed          {sanitize(change.get('qualname', ''), 80)}")
    print(f"    category       {change.get('category')}")
    print(f"    detail         {sanitize(change.get('detail', ''), 140)}")
    print(f"    location       {change.get('location', {}).get('path')}:"
          f"{change.get('location', {}).get('line')}")
    print(f"  affected         {sanitize(affected.get('qualname', ''), 80)} "
          f"({affected.get('kind')})")
    print(f"  depth            {match.get('depth')}")
    print("  evidence path:")
    for step in evidence.get("path", []):
        location = step.get("location") or {}
        print(f"    {step.get('from')} --{step.get('edge')}--> {step.get('to')}"
              f"  [{step.get('resolution')}/{step.get('confidence')}]"
              f"  {location.get('path', '?')}:{location.get('line', 0)}")
    for note in evidence.get("limitations", []):
        print(f"  limitation       {sanitize(note, 180)}")
    print("")
    print(f"  snapshots        old={evidence.get('snapshots', {}).get('old')} "
          f"new={evidence.get('snapshots', {}).get('new')}")
    print(f"  adapter          {evidence.get('adapter_version')}")
    return EXIT_OK


def cmd_slice(args: argparse.Namespace) -> int:
    root = _root(args)
    packet = engine.build_evidence_slice(
        root,
        args.impact_id,
        include_source=bool(getattr(args, "include_source", False)),
        context_lines=int(getattr(args, "context_lines", 4)),
    )
    if args.format == "json":
        _emit(json.dumps(packet, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    change = packet.get("change") or {}
    affected = packet.get("affected") or {}
    print(f"BUTTERFLY evidence slice {packet['impact_id']}")
    print(f"  status           {packet['analysis_status']}")
    print(f"  consequence      {packet['consequence']} ({packet['severity']} / {packet['confidence']})")
    if packet.get("failure_mode"):
        print(f"  failure_mode     {packet['failure_mode']}")
    if change.get("behavioral_signals"):
        print(f"  signals          {', '.join(change['behavioral_signals'])}")
    print(f"  changed          {sanitize(change.get('qualname', ''), 80)}")
    print(f"  affected         {sanitize(affected.get('qualname', ''), 80)}")
    print(f"  unresolved_slice {packet['unresolved_in_slice_count']} "
          f"(repo blocking: {packet['repo_blocking_unresolved_count']})")
    if packet["source_snippets"]:
        print(f"  snippets         {len(packet['source_snippets'])}")
        for snip in packet["source_snippets"]:
            print(f"    {sanitize(snip['path'], 70)}:{snip['target_line']}")
    print(f"  note             {packet['note']}")
    return EXIT_OK


def cmd_graph(args: argparse.Namespace) -> int:
    root = _root(args)
    graph, _coverage = _load_graph(root, use_cache=not args.no_cache)
    if args.format == "json":
        _emit(json.dumps(graph.to_dict(), indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    from .graph import to_dot

    _emit(to_dot(graph, max_nodes=args.limit, label=os.path.basename(root)), args)
    return EXIT_OK


def cmd_coverage(args: argparse.Namespace) -> int:
    root = _root(args)
    config = load_config(root)
    result = engine.index_repository(root, use_cache=not args.no_cache)
    document = coverage_report(result.build.graph, result.build.coverage, result.snapshot)
    document["analysis_status"] = (
        "COMPLETE" if not result.build.parse_errors and
        not any(u.get("blocking", True) for u in result.build.unresolved) else "PARTIAL"
    )
    if args.format == "json":
        _emit(json.dumps(document, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    print("BUTTERFLY coverage")
    print(f"  snapshot                 {document['snapshot']}")
    print(f"  files analysed           {document['files'].get('analyzed', 0)}")
    print(f"  python files             {result.build.coverage.get('python_files', 0)}")
    print(f"  parsed                   {result.build.coverage.get('parsed_ok', 0)}")
    print(f"  parse failures           {result.build.coverage.get('parse_failed', 0)}")
    print(f"  call sites               {document['call_resolution']['attempted_call_sites']}")
    print(f"  resolved call edges      {document['call_resolution']['resolved_call_edges']}")
    print(f"  resolution rate          {document['call_resolution']['rate']}")
    print(f"  (excl. local receivers)  "
          f"{document['call_resolution']['rate_excluding_local_receivers']}")
    print(f"  unresolved blocking      {document['unresolved']['blocking']}")
    print(f"  analysis status          {document['analysis_status']}")
    print("")
    print("  unresolved by category:")
    for category, count in sorted(document["unresolved"]["by_category"].items()):
        print(f"    {category:<28} {count}")
    return EXIT_OK


def cmd_tests(args: argparse.Namespace) -> int:
    root = _root(args)
    result = _run_analysis(root, args)
    engine.save_analysis(root, result.document)
    document = result.document["tests"]
    if args.format == "json":
        _emit(json.dumps(document, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    print("BUTTERFLY test selection")
    print(f"  full suite required  {document['full_suite_required']}")
    print(f"  selected tests       {document['selected_count']}")
    for test in document["selected"]:
        marker = "direct" if test.get("direct") else "transitive"
        print(f"    {sanitize(test['test'], 70):<70} {marker}")
    for trigger in document.get("triggers", []):
        print(f"  trigger: {sanitize(trigger, 160)}")
    print("")
    print("  unselected tests are NOT proven safe; this is a static selection plan.")
    return EXIT_OK


def cmd_simulate(args: argparse.Namespace) -> int:
    root = _root(args)
    if bool(args.remove) == bool(args.patch):
        raise UsageError("simulate requires exactly one of --remove or --patch")
    if args.remove:
        result = engine.simulate_removal(root, args.remove, base_rev=args.base)
        _emit(render(result.document, args.format), args)
        return EXIT_OK
    patch_text = _read_text(args.patch)
    patches = parse_patch(patch_text)
    left = engine.simulate_patch(root, patches, base_rev=args.base)
    if args.compare_with:
        right = engine.simulate_patch(root, parse_patch(_read_text(args.compare_with)),
                                      base_rev=args.base)
        document = {
            "tool": left.document["tool"],
            "comparison": {
                "mode": "compare-patches",
                "left": os.path.basename(args.patch),
                "right": os.path.basename(args.compare_with),
                "notes": ["Both sides are static predictions; neither is a runtime observation."],
            },
            "status": "COMPLETE" if left.document["status"] == right.document["status"] == "COMPLETE"
            else "PARTIAL",
            "diff": engine.compare_simulations(left, right),
            "left": left.document,
            "right": right.document,
        }
        if args.format == "json":
            _emit(json.dumps(document, indent=2, sort_keys=True) + "\n", args)
            return EXIT_OK
        _print_patch_comparison(document["diff"])
        return EXIT_OK
    _emit(render(left.document, args.format), args)
    return EXIT_OK


def _print_patch_comparison(diff: dict[str, Any]) -> None:
    print("BUTTERFLY patch comparison")
    for side in ("left", "right"):
        print(
            f"  {side:<6} status={diff[side].get('status', 'UNKNOWN')}"
            f"  affected={diff[side]['summary'].get('affected_entities', 0)}"
            f"  changes={diff[side]['changes'].get('changes', 0)}"
            f"  blocking_unresolved={diff[side].get('unresolved_blocking', 0)}"
        )
    print(f"  only in left   {len(diff['only_in_left'])}")
    for node in diff["only_in_left"][:20]:
        print(f"    {sanitize(node, 80)}")
    print(f"  only in right  {len(diff['only_in_right'])}")
    for node in diff["only_in_right"][:20]:
        print(f"    {sanitize(node, 80)}")
    print(f"  new consequences      {len(diff.get('new_consequences', []))}")
    print(f"  removed consequences  {len(diff.get('removed_consequences', []))}")
    unres_delta = diff.get("uncertainty_delta", {}).get("unresolved_blocking_delta", 0)
    print(f"  unresolved delta      {unres_delta:+d}")
    wf_delta = diff.get("workflow_delta") or {}
    if wf_delta.get("newly_impacted") or wf_delta.get("no_longer_impacted"):
        print(
            f"  workflows             +{len(wf_delta.get('newly_impacted', []))} "
            f"-{len(wf_delta.get('no_longer_impacted', []))}"
        )
    if diff.get("smaller_not_safer_warning"):
        print(f"  WARNING: {sanitize(diff['smaller_not_safer_warning'], 180)}")


def cmd_compare(args: argparse.Namespace) -> int:
    root = _root(args)
    left = engine.simulate_patch(root, parse_patch(_read_text(args.left)), base_rev=args.base)
    right = engine.simulate_patch(root, parse_patch(_read_text(args.right)), base_rev=args.base)
    document = {
        "tool": left.document["tool"],
        "comparison": {
            "mode": "compare-patches",
            "left": os.path.basename(args.left),
            "right": os.path.basename(args.right),
            "notes": ["Both sides are static predictions; neither is a runtime observation."],
        },
        "status": "COMPLETE" if left.document["status"] == right.document["status"] == "COMPLETE"
        else "PARTIAL",
        "diff": engine.compare_simulations(left, right),
    }
    if args.format == "json":
        _emit(json.dumps(document, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    _print_patch_comparison(document["diff"])
    return EXIT_OK


def cmd_policy(args: argparse.Namespace) -> int:
    root = _root(args)
    result = _run_analysis(root, args)
    engine.save_analysis(root, result.document)
    if args.format == "json":
        _emit(json.dumps(result.policy, indent=2, sort_keys=True) + "\n", args)
    else:
        print("BUTTERFLY policy")
        print(f"  verdict        {result.policy['verdict']}")
        for rule in result.policy["rules"]:
            marker = "triggered" if rule["triggered"] else "-"
            print(f"  {rule['rule_id']:<10} {rule['type']:<32} {marker:<10} {rule['verdict']}")
            for detail in rule.get("details", [])[:3]:
                print(f"      {sanitize(detail, 140)}")
        print("")
        print(result.policy["note"])
    return _policy_exit(result.policy, result.document, args)


def cmd_check(args: argparse.Namespace) -> int:
    root = _root(args)
    result = _run_analysis(root, args)
    engine.save_analysis(root, result.document)
    if args.format == "human":
        _emit(render(result.document, "human"), args)
    elif args.format == "markdown":
        _emit(render(result.document, "markdown"), args)
    else:
        _emit(render(result.document, "json"), args)
    return _policy_exit(result.policy, result.document, args)


def _policy_exit(policy: dict[str, Any], document: dict[str, Any],
                 args: argparse.Namespace) -> int:
    verdict = policy.get("verdict")
    strict = getattr(args, "strict", False)
    effective_status = policy.get("effective_status", document.get("status"))
    if policy.get("verdict") == "FAIL":
        return EXIT_POLICY
    if strict and effective_status != "COMPLETE":
        _note("strict mode: analysis is incomplete, so a decision cannot be made")
        return EXIT_INCOMPLETE
    if verdict == "UNKNOWN":
        return EXIT_INCOMPLETE
    if verdict == "WARN" and getattr(args, "strict_warn", False):
        return EXIT_POLICY
    return EXIT_OK


def cmd_report(args: argparse.Namespace) -> int:
    root = _root(args)
    document = engine.load_analysis(root)
    if document is None:
        raise UsageError("no stored analysis to render",
                         hint="run 'butterfly analyze' or 'butterfly check' first")
    _emit(render(document, args.format), args)
    return EXIT_OK


def cmd_cache(args: argparse.Namespace) -> int:
    root = _root(args)
    command = args.cache_command or "status"
    if command == "clear":
        removed = clear_cache(root)
        document = {"cleared": removed, "path": os.path.join(CONFIG_DIR, "cache.sqlite3")}
        if args.format == "json":
            _emit(json.dumps(document, indent=2, sort_keys=True) + "\n", args)
        else:
            print(f"cache cleared: {document['path']}" if removed else "cache already empty")
        return EXIT_OK
    config = load_config(root)
    document = cache_status(root, config_fingerprint=config.fingerprint())
    if args.format == "json":
        _emit(json.dumps(document, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK
    print("BUTTERFLY cache")
    print(f"  path      {document['path']}")
    print(f"  entries   {document.get('entries', 0)}")
    print(f"  size      {document.get('size_bytes', 0)} bytes")
    return EXIT_OK


def cmd_version(args: argparse.Namespace) -> int:
    print(f"butterfly {__version__}")
    return EXIT_OK


def cmd_backend(args: argparse.Namespace) -> int:
    from .adapters import DEFAULT_ADAPTER_REGISTRY

    sub = getattr(args, "backend_command", None) or "status"
    lang = getattr(args, "language", None)
    summary = DEFAULT_ADAPTER_REGISTRY.summary()
    adapters = summary.get("adapters", {})
    if lang:
        if lang not in adapters:
            raise UsageError(
                f"unknown adapter language {lang!r}",
                hint="registered: " + ", ".join(sorted(adapters)),
            )
        selected = {lang: adapters[lang]}
    else:
        selected = adapters
    payload = {
        "command": f"backend {sub}",
        "ir_schema_version": summary.get("ir_schema_version", 1),
        "adapters": selected,
        "setup_notes": {
            "typescript": (
                "Optional non-executing backend requires Node and npm typescript@4/5 installed under "
                ".butterfly-backends/ts, ~/.butterfly/backends/ts, or BUTTERFLY_TS_BACKEND."
            )
        },
        "ok": all(v["availability"]["available"] or not v["capability"].get("optional_backend")
                  for v in selected.values()) if not lang else bool(selected[lang]["availability"]["available"]),
    }
    if getattr(args, "format", "human") == "json":
        _emit(json.dumps(payload, indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK if payload["ok"] else EXIT_INTERNAL
    print(f"BUTTERFLY backend {sub}")
    for name, info in sorted(selected.items()):
        av = info["availability"]
        cap = info["capability"]
        print(
            f"  {name:<14} {av['status']:<12} version={av.get('backend_version', '') or '-':<10} "
            f"{sanitize(av.get('reason', ''), 120)}"
        )
        if cap.get("optional_backend"):
            print(f"    limits:      {sanitize('; '.join(cap.get('limitations', [])), 140)}")
    return EXIT_OK if payload["ok"] else EXIT_INTERNAL


def cmd_evidence(args: argparse.Namespace) -> int:
    from .evidence import (
        classify_bundle,
        clear_evidence,
        import_evidence,
        load_evidence_store,
    )
    from .services import load_services_file

    root = _root(args)
    sub = getattr(args, "evidence_command", None) or "status"
    fmt = getattr(args, "format", "human")
    cfg = load_config(root)
    snapshot = fs_snapshot(root, cfg)
    head_sha = gitutil.rev_parse(root, "HEAD") if gitutil.is_repository(root) else None
    services = load_services_file(root)
    known_services = {s.name for s in services}

    if sub in ("import", "validate"):
        bundle = import_evidence(
            root,
            args.file,
            fmt=getattr(args, "evidence_type", "auto"),
            git_sha=getattr(args, "git_sha", None),
            label=getattr(args, "label", None),
            source_id=getattr(args, "source_id", None),
            persist=(sub == "import"),
        )
        cls = classify_bundle(
            bundle,
            snapshot=snapshot,
            head_sha=head_sha,
            known_services=known_services,
        )
        payload = {
            "command": f"evidence {sub}",
            "persisted": sub == "import",
            "artifact": {
                "evidence_id": bundle.evidence_id,
                "format": bundle.format,
                "source_kind": bundle.source_kind,
                "label": bundle.label,
                "git_sha": bundle.git_sha,
                "record_count": len(bundle.records),
                "diagnostics": bundle.diagnostics,
            },
            "classification": cls,
        }
        if fmt == "json":
            _emit(json.dumps(payload, indent=2, sort_keys=True) + "\n", args)
        else:
            print(f"BUTTERFLY evidence {sub}")
            print(f"  id             {bundle.evidence_id}")
            print(f"  format         {bundle.format} ({bundle.source_kind})")
            print(f"  records        {len(bundle.records)}")
            print(f"  compatibility  {cls['compatibility']} (authoritative={cls['authoritative']})")
            for reason in cls["reasons"][:4]:
                print(f"  note           {sanitize(reason, 120)}")
        return EXIT_OK

    if sub == "clear":
        removed = clear_evidence(root)
        payload = {"command": "evidence clear", "removed": removed}
        if fmt == "json":
            _emit(json.dumps(payload, indent=2, sort_keys=True) + "\n", args)
        else:
            print(f"BUTTERFLY evidence clear: {'removed' if removed else 'none present'}")
        return EXIT_OK

    bundles = load_evidence_store(root)
    if sub == "inspect":
        target = args.evidence_id
        matched = next((b for b in bundles if b.evidence_id == target), None)
        if matched is None:
            raise UsageError(f"evidence artifact not found: {target}")
        cls = classify_bundle(
            matched,
            snapshot=snapshot,
            head_sha=head_sha,
            known_services=known_services,
        )
        payload = {"artifact": matched.to_dict(), "classification": cls}
        if fmt == "json":
            _emit(json.dumps(payload, indent=2, sort_keys=True) + "\n", args)
        else:
            print(f"BUTTERFLY evidence {matched.evidence_id}")
            print(f"  format         {matched.format} ({matched.source_kind})")
            print(f"  records        {len(matched.records)}")
            print(f"  compatibility  {cls['compatibility']} (authoritative={cls['authoritative']})")
            for rec in matched.records[:10]:
                print(f"    {rec.kind:<14} {sanitize(rec.src or rec.file, 50)} -> {sanitize(rec.dst or str(len(rec.lines)) + ' lines', 50)}")
        return EXIT_OK

    items = []
    for b in bundles:
        cls = classify_bundle(b, snapshot=snapshot, head_sha=head_sha, known_services=known_services)
        items.append({
            "evidence_id": b.evidence_id,
            "format": b.format,
            "source_kind": b.source_kind,
            "label": b.label,
            "git_sha": b.git_sha,
            "record_count": len(b.records),
            "classification": cls,
        })
    payload = {"command": f"evidence {sub}", "count": len(items), "artifacts": items}
    if fmt == "json":
        _emit(json.dumps(payload, indent=2, sort_keys=True) + "\n", args)
    else:
        print(f"BUTTERFLY evidence {sub} ({len(items)} artifact(s))")
        for it in items:
            c = it["classification"]
            print(f"  {it['evidence_id']}  {it['format']:<14} {c['compatibility']:<16} records={it['record_count']}")
    return EXIT_OK


def cmd_workspace(args: argparse.Namespace) -> int:
    from .graph import to_dot
    from .workspace import (
        analyze_workspace,
        load_workspace_manifest,
        workspace_status,
        write_workspace_manifest,
    )

    root = _root(args)
    sub = getattr(args, "workspace_command", None) or "status"
    fmt = getattr(args, "format", "human")
    manifest = getattr(args, "manifest", None)

    if sub == "init":
        path = write_workspace_manifest(root, getattr(args, "repos", None), overwrite=bool(args.force))
        payload = {"command": "workspace init", "manifest": path}
        if fmt == "json":
            _emit(json.dumps(payload, indent=2, sort_keys=True) + "\n", args)
        else:
            print(f"workspace manifest: {path}")
        return EXIT_OK

    if sub == "validate":
        mf = load_workspace_manifest(root, manifest_path=manifest)
        payload = {"command": "workspace validate", "valid": True, "manifest": mf.to_dict()}
        if fmt == "json":
            _emit(json.dumps(payload, indent=2, sort_keys=True) + "\n", args)
        else:
            print(f"BUTTERFLY workspace validate: {mf.name} ({len(mf.repositories)} repositories)")
        return EXIT_OK

    if sub == "status":
        st = workspace_status(root, manifest_path=manifest)
        if fmt == "json":
            _emit(json.dumps(st, indent=2, sort_keys=True) + "\n", args)
        else:
            print(f"BUTTERFLY workspace {st['name']} status={st['status']}")
            for r in st["repositories"]:
                print(f"  {r['id']:<18} {r['state']:<18} {r['path']} {r['head_sha'][:10]}")
        return EXIT_OK

    mode = _mode(args) if sub == "analyze" else "working-tree"
    result = analyze_workspace(
        root,
        manifest_path=manifest,
        mode=mode,
        base=getattr(args, "base", None),
        head=getattr(args, "head", None),
        direct=getattr(args, "direct", False),
        use_cache=not getattr(args, "no_cache", False),
        max_depth=getattr(args, "depth", None) or 12,
        max_findings=getattr(args, "max_findings", None) or 1000,
    )
    fed_graph = result.pop("_graph_new", None)

    if sub == "graph":
        if fmt == "dot":
            _emit(to_dot(fed_graph, max_nodes=getattr(args, "limit", 5000), label="workspace"), args)
        else:
            _emit(json.dumps(fed_graph.to_dict(), indent=2, sort_keys=True) + "\n", args)
        return EXIT_OK

    if fmt == "json":
        _emit(json.dumps(result, indent=2, sort_keys=True) + "\n", args)
    else:
        ws = result["workspace"]
        imp = result["impact"]["summary"]
        print(f"BUTTERFLY workspace {sub}: {ws['name']}  status={result['status']}")
        print(f"  snapshot       {ws['snapshot_fingerprint']}")
        print(f"  repositories   {len(ws['repositories'])}  bridges={imp.get('cross_repo_bridges', 0)}")
        print(f"  findings       {imp.get('affected_entities', 0)}  cross_repo={imp.get('cross_repo_findings', 0)}")
        for f in result["impact"]["findings"][:10]:
            w = f.get("workspace") or {}
            print(
                f"  {f['severity'].upper():<6} {sanitize(f['change']['qualname'], 40)} -> "
                f"{sanitize(f['affected']['qualname'], 45)} (cross_repo={w.get('cross_repo')})"
            )
    if sub == "analyze" and getattr(args, "require_complete", False) and result["status"] != "COMPLETE":
        return EXIT_INCOMPLETE
    return EXIT_OK


def cmd_architecture(args: argparse.Namespace) -> int:
    from .architecture import evaluate_architecture, load_architecture_spec

    root = _root(args)
    sub = getattr(args, "arch_command", None) or "check"
    fmt = getattr(args, "format", "human")
    spec = load_architecture_spec(root)
    result = _run_analysis(root, args)
    arch_doc = evaluate_architecture(
        result.old_graph,
        result.new_graph,
        spec,
        change_set=result.change_set,
    )
    arch_doc["analysis_status"] = result.document["status"]

    if sub == "explain":
        vid = args.violation_id
        match = next(
            (v for v in (arch_doc["violations"] + arch_doc.get("resolved_violations", [])) if v["violation_id"] == vid),
            None,
        )
        if match is None:
            raise UsageError(f"architecture violation not found: {vid}")
        if fmt == "json":
            _emit(json.dumps(match, indent=2, sort_keys=True) + "\n", args)
        else:
            print(f"BUTTERFLY architecture explain {vid}")
            print(f"  rule           {match['rule_id']} ({match['rule_type']}) [{match['state']}]")
            print(f"  severity       {match['severity']}")
            print(f"  message        {sanitize(match['message'], 160)}")
            print(f"  remediation    {sanitize(match.get('remediation', ''), 160)}")
        return EXIT_OK

    if fmt == "json":
        _emit(json.dumps(arch_doc, indent=2, sort_keys=True) + "\n", args)
    else:
        s = arch_doc["summary"]
        print(f"BUTTERFLY architecture {sub}: verdict={arch_doc['verdict']} status={arch_doc['analysis_status']}")
        print(f"  rules          {arch_doc['rules_count']}  total={s['total']} new={s['new']} existing={s['existing']} resolved={s['resolved']} cycles={s['cycles']}")
        for v in arch_doc["violations"][:12]:
            print(f"  [{v['state'].upper():<8}] {v['violation_id']} {v['rule_id']} {sanitize(v['message'], 120)}")

    if sub == "check":
        if getattr(args, "strict", False) and arch_doc["analysis_status"] != "COMPLETE":
            return EXIT_INCOMPLETE
        if arch_doc["verdict"] == "FAIL":
            return EXIT_POLICY
    return EXIT_OK


def cmd_history(args: argparse.Namespace) -> int:
    from .evolution import symbol_history

    root = _root(args)
    doc = symbol_history(
        root,
        args.symbol,
        rev_range=getattr(args, "rev_range", "HEAD") or "HEAD",
        limit=getattr(args, "limit", 15),
        use_cache=not getattr(args, "no_cache", False),
    )
    if getattr(args, "format", "human") == "json":
        _emit(json.dumps(doc, indent=2, sort_keys=True) + "\n", args)
    else:
        print(f"BUTTERFLY history: {doc['resolved_symbol']} ({len(doc['change_events'])} change(s) in {doc['commits_scanned']} commits)")
        for ev in doc["change_events"][:10]:
            print(f"  {ev['short_sha']}  {','.join(ev['categories']):<22}  {sanitize(ev['subject'], 80)}")
        for hc in doc["historical_co_changes"][:5]:
            print(f"  co-changed (historical_correlation): {hc['symbol']} ({hc['count']}x)")
    return EXIT_OK


def cmd_evolution(args: argparse.Namespace) -> int:
    from .evolution import analyze_evolution

    root = _root(args)
    rev_range = getattr(args, "rev_range", None)
    if not rev_range:
        from_ref = getattr(args, "from_ref", None)
        to_ref = getattr(args, "to_ref", "HEAD") or "HEAD"
        rev_range = f"{from_ref}..{to_ref}" if from_ref else to_ref
    doc = analyze_evolution(
        root,
        rev_range=rev_range,
        limit=getattr(args, "limit", 15),
        use_cache=not getattr(args, "no_cache", False),
    )
    if getattr(args, "format", "human") == "json":
        _emit(json.dumps(doc, indent=2, sort_keys=True) + "\n", args)
    else:
        t = doc["trends"]
        print(f"BUTTERFLY evolution ({doc['commits_analyzed']} commits)")
        print(
            f"  deltas         nodes={t['node_delta']:+d} edges={t['edge_delta']:+d} "
            f"cross_mod={t['cross_module_edge_delta']:+d} cycles={t['cycle_delta']:+d} unres={t['unresolved_delta']:+d}"
        )
        for c in doc["co_change_correlations"][:5]:
            print(f"  correlation    {c['file_a']} <-> {c['file_b']} ({c['co_change_count']}x) [{c['provenance']}]")
    return EXIT_OK


def _read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            return handle.read()
    except OSError as exc:
        raise UsageError(f"cannot read {path}: {exc.strerror}") from exc


COMMANDS = {
    "init": cmd_init,
    "doctor": cmd_doctor,
    "index": cmd_index,
    "status": cmd_status,
    "analyze": cmd_analyze,
    "diff": cmd_diff,
    "impact": cmd_impact,
    "explain": cmd_explain,
    "slice": cmd_slice,
    "graph": cmd_graph,
    "coverage": cmd_coverage,
    "tests": cmd_tests,
    "simulate": cmd_simulate,
    "compare": cmd_compare,
    "policy": cmd_policy,
    "check": cmd_check,
    "report": cmd_report,
    "cache": cmd_cache,
    "backend": cmd_backend,
    "evidence": cmd_evidence,
    "workspace": cmd_workspace,
    "architecture": cmd_architecture,
    "history": cmd_history,
    "evolution": cmd_evolution,
    "version": cmd_version,
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "version", False) and not getattr(args, "command", None):
        return cmd_version(args)
    if not getattr(args, "command", None):
        parser.print_help()
        return EXIT_USAGE
    if args.command == "policy" and not getattr(args, "policy_command", None):
        parser.parse_args(["policy", "--help"])
        return EXIT_USAGE
    try:
        return COMMANDS[args.command](args)
    except ButterflyError as exc:
        _emit_error(exc, args)
        return exc.exit_code
    except KeyboardInterrupt:
        print("", file=sys.stderr)
        print("butterfly: interrupted", file=sys.stderr)
        return 130
    except (OSError, ValueError) as exc:
        if os.environ.get("BUTTERFLY_DEBUG"):
            raise
        print(f"butterfly: E_OPERATIONAL {sanitize(str(exc), 300)}", file=sys.stderr)
        return EXIT_INTERNAL
    except Exception as exc:  # pragma: no cover - last-resort guard
        if os.environ.get("BUTTERFLY_DEBUG"):
            raise
        print(f"butterfly: E_INTERNAL {exc.__class__.__name__}: {sanitize(str(exc), 300)}",
              file=sys.stderr)
        print("butterfly: set BUTTERFLY_DEBUG=1 for a traceback", file=sys.stderr)
        return EXIT_INTERNAL


def _emit_error(exc: ButterflyError, args: argparse.Namespace) -> None:
    if getattr(args, "format", None) == "json":
        print(json.dumps({"error": exc.to_dict()}, indent=2, sort_keys=True), file=sys.stderr)
        return
    print(f"butterfly: {exc.code} {exc.message}", file=sys.stderr)
    if exc.detail:
        print(f"  detail: {sanitize(exc.detail, 300)}", file=sys.stderr)
    if exc.hint:
        print(f"  hint:   {exc.hint}", file=sys.stderr)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
