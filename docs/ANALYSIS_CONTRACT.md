# Analysis contract

This is the precise, auditable statement of what Butterfly resolves, how, and
what it refuses to resolve. Every rule here corresponds to code in
`butterfly/resolve.py` / `butterfly/pyextract.py` and to tests in
`tests/test_resolution.py`.

## 1. Modules

- A file at `pkg/mod.py` is module `pkg.mod`; `pkg/__init__.py` is module `pkg`.
- Modules come from the snapshot only. Files outside the analysis roots are
  invisible.
- Two files mapping to the same module name (e.g. `app.py` and `app/__init__.py`)
  collide: the second is recorded as `W_MODULE_COLLISION` and its symbols get a
  path-hash suffix. No symbols are merged.

## 2. Imports and bindings

| Form | Binding created |
|---|---|
| `import a.b` | module `a.b`, bound as `a` (attribute access `a.b.f` resolves through the module chain) |
| `import a.b as c` | module `a.b` bound as `c` |
| `from a import b` | symbol `a.b` if first-party (following explicit re-exports across package `__init__.py`/module bindings), else external |
| `from a import b as c` | same, bound as `c` |
| `from . import x` / `from .m import y` | relative resolution against the current package; unresolvable relative imports stay unresolved |
| `from __future__ import ...` | ignored (not a dependency) |
| `from a import *` | recorded as unresolved `star_import` (blocking); no bindings are invented |

A first-party module that is missing from the snapshot is **not** treated as
external: it is recorded as `unresolved_import` with reason
`first_party_module_not_found`, because the missing evidence matters. Third-party
modules produce `external` nodes and no further traversal.

## 3. Names

Resolution order for a bare name inside a function:

1. `self` / `cls` / `super()` (method ownership through the enclosing class or bases),
2. `global x` removes `x` from local shadowing so module-level symbols/bindings apply; `nonlocal x` preserves closure shadowing so `x` never leaks to module globals,
3. local bindings of the enclosing function (parameters, assignments, `with ... as`, `except ... as`, imports inside the function):
   - unambiguous single alias (`f = mod.fn`) or single-constructor callable (`obj = MyCallable()`) resolves statically (`RESOLVED`),
   - conditional expression assignments (`fn = a if cond else b`): constant literal conditions (`True`/`False`/`None`/`not <const>`) select the single reachable branch; non-constant or nested conditions resolve distinct reachable candidates or stay `ambiguous_receiver` if multiple/conflicting,
   - conflicting/conditional assignments stay unresolved (`ambiguous_receiver` with candidates),
   - unknown/factory assignments stay `local_binding` (informational),
   - comprehension loop variables are scoped to the comprehension expression only,
4. module top-level symbols,
5. module bindings created by imports,
6. builtins → `builtin` (no edge, no unresolved record).

Local shadowing is flow-insensitive: if a parameter or dynamic assignment binds a name anywhere in the function, it shadows the module name conservatively.

## 4. Attribute chains

| Expression | Rule | Result |
|---|---|---|
| `mod.func()` | module binding + top symbol | resolved (`STATIC`) |
| `mod.Class.method()` | module → class → method (walking bases) | resolved (`STATIC`) |
| `pkg.sub.mod.func()` | dotted module chain then symbol | resolved (`STATIC`) |
| `self.method()` | enclosing class, walking bases | resolved (`STATIC`) |
| `super().method()` | resolved base classes (skipping current class) | resolved (`STATIC`) |
| `self.attr.method()` | unambiguous `self.attr = Class()` | resolved (`STATIC`) |
| `self.attr.method()` | class/instance attribute annotation `attr: Class` | inferred (`HEURISTIC`) |
| `self.attr.method()` | untracked attribute type | `instance_attribute`, no edge |
| `obj = Cls(); obj.method()` | unambiguous single constructor assignment | resolved (`STATIC`) |
| `Cls().method()` | chained constructor call (`__new__` classes marked `INFERRED` / `HEURISTIC`; factory functions follow return annotation as `INFERRED` / `HEURISTIC` or stay `local_binding`) | resolved (`STATIC`) or `INFERRED` |
| `(a if cond else b)(...)` | inline conditional call: constant condition selects reachable branch; unknown condition resolves single shared target or records `ambiguous_receiver` | resolved (`STATIC`) or `ambiguous_receiver` |
| `if c: obj = A() else: obj = B(); obj.m()` | conflicting constructor assignments | `ambiguous_receiver` with candidates, no edge |
| `def f(obj: Cls): obj.method()` | single non-builtin class type annotation | inferred (`HEURISTIC`, `potential_consequence`) |
| `self.method().other()` | chained call result | `chained_call_result`, no edge |
| `obj.method()` where `obj` is an untyped parameter/factory | type unknown | `local_binding`, no edge |
| `Class.method()` | class symbol + method | resolved (`STATIC`) |
| anything else | — | `unknown_base` / `unresolved_attribute` with candidates |

Candidate lists are offered for humans (names that exist somewhere in the
project), but a candidate is never promoted to an edge.

## 5. Decorators, routes and endpoints

Supported route decorator roots: `app`, `bp`, `router`, `api`, `blueprint`
(`route`, `get`, `post`, `put`, `patch`, `delete`) with a literal path string.
Deduplication: an endpoint node is keyed by `endpoint:<METHOD> <path>`, so the
same route declared in two files (or in the app and in an OpenAPI document) is one
endpoint entity, not two. `exposes_api` links handler → endpoint.

Unsupported route constructs (dynamic paths, computed URLs, class-based views)
produce `unresolved_endpoint` records and are counted in coverage.

## 6. HTTP consumers

A `requests.post(...)`, `requests.get(...)`, `httpx.*`, `session.*` or
`client.*` call with a **literal** URL/path that matches a declared endpoint
creates `consumes_api` with `resolution=inferred` and
`confidence=heuristically_inferred` (`note: matched by literal URL path; runtime
routing may differ`). A non-literal URL is `dynamic_api_consumer`, blocking: the
consumer relationship is unknown, not absent.

URL similarity alone never creates a service relationship.

## 7. SQL

Statements are extracted from calls whose name suggests SQL (`execute`,
`executemany`, `fetchall`, `fetchone`, `raw`) when an argument is a string
literal, plus module-level SQL strings in `migrations/*.sql`.

Parsed statements: `SELECT` (tables in `FROM`/`JOIN`, columns in the select list
and `WHERE`), `INSERT INTO t (cols)`, `UPDATE t SET cols`, `DELETE FROM t`.
Parameter placeholders (`?`, `%s`, `:name`) are not interpreted.

A non-literal SQL argument is `dynamic_sql`, blocking: the database dependencies
of that statement are unknown.

Schema comes from `CREATE TABLE` statements in `.sql` files; when no schema
exists, columns referenced by queries still create `column:` nodes marked
`from_sql`, and the coverage document reports `schema_objects_declared = 0` so a
reviewer knows the declarations are absent.

## 8. Configuration

- Declaration sources: `migrations/*.sql` (no), `.env`, `.env.*`, `*.ini`,
  `config.*`, and `class Settings` field declarations in Python.
- A configuration key is identified by its **name** (`CHECKOUT_CURRENCY`), shared
  across files, with `declared_in` and `declarations` recording every place it is
  declared.
- Reads: `settings.NAME`, `config.NAME`, `os.environ["NAME"]`, `os.getenv("NAME")`
  create `configures` / `env_var` edges.
- A read of an undeclared key is a *possible* dynamic configuration source: it is
  reported (`config_key` node marked `declared: false`) and never silently
  treated as valid.
- Values are never copied into reports. Only key names, file paths and line
  numbers appear. `tests/test_security.py::SecretHygieneTests` asserts a secret
  literal from a `.env` fixture does not appear anywhere in the JSON report.

## 9. Events

Publisher: `<bus|publisher|producer>.publish("topic", ...)` (and `EventBus`/`Bus`/`EventEmitter` instances) with a literal topic.
Subscriber: `@bus.subscribe("topic")` / `@subscriber("topic")` decorators with a literal topic.
Scoped buses (`EventBus(namespace="orders")`, `env=`, or `service=`) scope published/subscribed topics as `<namespace>::<topic>` so distinct namespaces do not collide.
Dynamic topics (`publish(topic_var)`) record `dynamic_event` (blocking) so unknown event edges never pass a strict gate silently.
During impact analysis (`R13-EVENT-FLOW`), semantic changes to a publisher or `event:` node propagate 1 hop forward via `PUBLISHES -> EVENT` to `SUBSCRIBES` handlers and continue reverse-BFS along dependents as `potential` consequences.

Declared subscriptions in `.butterfly/workflows.json` are `declared` evidence,
never `resolved`.

## 10. Workflows

`.butterfly/workflows.json`:

```json
{"schema_version": 1,
 "workflows": [{"id": "checkout", "name": "Customer checkout",
                "criticality": "critical",
                "members": ["function:app.api.checkout", "table:orders",
                            "event:order.created"]}]}
```

Members that do not exist in the graph produce `unresolved_workflow_member`
records, and the workflow is still created so impact can name it. Workflow
membership edges are `depends_on` with `resolution=declared`.

## 11. Semantic differencing rules

A change is *semantic* when it can alter behaviour or an interface:

- body hash change (excluding docstring) → `function_body_changed`;
- parameter list/defaults/annotation change → `signature_changed`;
- return annotation → `return_annotation_changed`;
- decorator set → `decorator_changed`;
- docstring-only change → `docstring_changed` (non-semantic);
- constant value hash change → `const_value_changed`;
- class bases → `inheritance_changed`;
- import set → `import_added` / `import_removed` (alias-only changes are
  non-semantic);
- SQL/OpenAPI/config/event entities: compared as entities, not text.

Renames: a removed symbol plus an added symbol with an identical body/signature
hash in the same module is reported as a *possible rename* (`renamed` heuristic in
`detail`), keeping it visible as uncertain rather than asserting identity.

## 12. Refusals (explicit non-goals in 0.1)

- No type inference, no points-to analysis, no interprocedural data flow.
- No evaluation of f-strings/`format`/concatenation into SQL or URLs.
- No reflection, monkey patching, DI container or plugin registry resolution.
- No runtime evidence (coverage/traces) import in 0.1.
- No non-Python code analysis (declared, counted, reported as blocking).

Each refusal is a documented limitation with a stable code, not an omission.
