# Product specification

This document defines what Butterfly is required to do. Behaviour that exists in
the code but is not described here is either an internal detail or a defect;
behaviour described here that is missing is a defect.

## 1. Analysis contract (summary)

An analysis compares two **snapshots** of one repository. A snapshot is a
content-addressed set of discovered files with a stable identifier (`snap:<digest>`).
Supported snapshot sources:

| Mode | Old snapshot | New snapshot |
|---|---|---|
| `--base REV --head REV` (default) | merge base | `REV` |
| `--base REV --head REV --direct` | `REV` | `REV` |
| `--staged` | `HEAD` | Git index |
| `--working-tree` | `HEAD` | filesystem |

Snapshots are never mixed: every node, edge and finding carries its snapshot
identity, and the old/new graphs are separate objects for the whole analysis.

Output status is one of:

- `COMPLETE` — every supported file parsed, no blocking ambiguity, no truncation.
- `PARTIAL` — at least one blocking limitation (unresolved blocking reference,
  dynamic construct, unsupported code file, unreadable file) or a truncated
  traversal.

`PARTIAL` never degrades to `COMPLETE` silently and never implies safety.

## 2. Supported entities

Nodes: `repository`, `module`, `function`, `method`, `class`, `constant`, `test`,
`endpoint`, `table`, `column`, `migration`, `config_key`, `env_var`, `event`,
`workflow`, `external`.

Edges: `defines`, `contains`, `imports`, `calls`, `references`, `inherits`,
`reads`, `writes`, `publishes`, `subscribes`, `exposes_api`, `consumes_api`,
`configures`, `tests`, `depends_on`.

Every relationship crossing a layer (SQL, OpenAPI, configuration, events,
workflows) is a node in the graph, not a string in a footnote, so it can be
reached by traversal and cited as evidence.

## 3. Semantic change categories

Function-level: `function_added`, `function_removed`, `function_body_changed`,
`signature_changed`, `return_annotation_changed`, `decorator_changed`,
`docstring_changed`.

Class-level: `class_added`, `class_removed`, `inheritance_changed`,
`method_added`, `method_removed`.

Module-level: `module_added`, `module_removed`, `const_added`, `const_removed`,
`const_value_changed`, `import_added`, `import_removed`.

Contract-level: `endpoint_added`, `endpoint_removed`, `endpoint_method_changed`,
`request_field_added`, `request_field_removed`, `response_field_removed`,
`response_field_added`, `schema_object_removed`, `column_removed`,
`column_added`, `column_type_changed`, `table_removed`, `config_key_added`,
`config_key_removed`, `config_declaration_removed`, `config_value_changed`,
`event_added`, `event_removed`, `event_consumed`, `event_unconsumed`.

Non-semantic edits (comments, whitespace, formatting, docstrings) are classified
as such and produce no impact findings. They are still reported as file changes
so the reviewer can see what was classified and why.

## 4. Consequence rules

Each change category selects relevant edge kinds and a severity. Details are in
`docs/POLICY_RULES.md` and `butterfly/impact.py` (`RULES`). Summarised:

| Change | Traverses | Typical severity |
|---|---|---|
| `function_removed`, `method_removed` | calls, references, imports, tests | high |
| `signature_changed` | calls, tests | high |
| `function_body_changed` | calls, tests | low (medium through tests) |
| `const_value_changed`, `const_removed` | references, imports | medium |
| `endpoint_removed`, `response_field_removed` | consumes_api, exposes_api | high |
| `column_removed`, `table_removed` | reads, writes | high |
| `config_key_removed`, `config_declaration_removed` | configures | high |
| `event_removed` | subscribes, publishes | medium/high |

Severity is *potential impact if the relationship holds at runtime*. It is never
a probability and never a confidence.

## 5. Evidence

Every finding contains:

- `impact_id` (`IMPACT-0001`…, deterministic for identical input),
- the triggering change (category, entity, snapshot, location),
- the affected entity and its kind,
- the dependency path (ordered edges with kinds),
- source locations for each hop,
- resolution grade per hop,
- the rule identifier that selected it,
- the consequence kind (`confirmed_dependency`, `potential_consequence`,
  `unresolved_consequence`),
- limitations that reduce certainty,
- the analyzer and adapter versions.

`butterfly explain IMPACT-0007` re-derives the finding from the persisted
analysis document; it does not re-run analysis and does not invent prose.

## 6. Uncertainty

Limitation codes: `UNRESOLVED_REFERENCES`, `DYNAMIC_CONSTRUCTS`,
`UNSUPPORTED_LANGUAGES`, `PARSE_ERRORS`, `STALE_INDEX`, `TRUNCATED_TRAVERSAL`,
`LOCAL_RECEIVER_CALLS`, `INSTANCE_ATTRIBUTES_UNTRACKED`,
`MISSING_CONTRACT_ARTIFACTS`, `STATIC_ANALYSIS_ONLY`, `CACHE_DISABLED`.

Each limitation has a severity (`blocking` or `info`), a count and, where useful,
the contributing categories. Blocking limitations force `PARTIAL`.

## 7. Policy

Policy is evaluated separately from findings. Verdicts: `PASS`, `WARN`, `FAIL`,
`UNKNOWN`. Rules, defaults and the exit-code mapping are in
`docs/POLICY_RULES.md`. Policy cannot suppress blocking uncertainty: with
`unknown_handling = "fail"`, or `--require-complete`, an incomplete analysis
cannot produce `PASS`.

## 8. Test selection

`butterfly tests` emits a selection plan: `selected` tests with the evidence that
selected them, plus reasons the plan is narrowed or escalated:

- global fixture change, lockfile change, test-runner configuration change,
  broad build change,
- unresolved blocking references,
- changes to shared infrastructure.

The plan states explicitly that unselected tests are **not** proven safe, and
`full_suite_required` is set whenever the evidence is insufficient. Butterfly
does not execute tests.

## 9. Simulation

`butterfly simulate --patch FILE` and `simulate --remove-symbol NAME` analyse a
hypothetical tree via an in-memory overlay. The working tree, the index and Git
state are untouched (verified by tests that compare `git status --porcelain=v1`
and file hashes before and after). `compare --left A --right B` reports
differences in consequences between two hypothetical patches.

## 10. Reports

Formats: `human` (default, terminal, no colour required), `json` (versioned,
machine-readable, stable key order), `markdown`, `sarif` (2.1.0 with locations and
rules). Diagnostics go to stderr; results go to stdout; `NO_COLOR` and
non-TTY output never emit ANSI escapes.

## 11. Performance requirements

Measured, not assumed: see `docs/PERFORMANCE.md`. Requirements that the design
enforces rather than hopes for:

- every traversal is bounded by depth and node budget, and reports truncation,
- no algorithm enumerates all paths in a cyclic graph,
- indexing is incremental only at the per-file fact level; repository resolution
  is always recomputed, so cache staleness cannot change results.

## 12. Non-goals for 0.1

- Languages other than Python (declared as unsupported, counted, and reported).
- Runtime execution, coverage collection, test running.
- Networked or multi-repository analysis.
- Type inference or points-to analysis beyond the documented heuristics.
- Autonomous merge decisions.
