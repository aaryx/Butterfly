# Language support

Capability is declared per language and per category. A language is only "supported"
for the categories listed here, and reports state the adapter version so a result
can be tied to the rules that produced it.

## Python — adapter `python@0.1.0` (implemented, verified)

Parser: CPython standard library `ast` against Python 3.14 grammar. Files are read
as bytes, decoded as UTF-8 (a decode failure is `unreadable`, not a crash), and
parsed; a syntax error yields `parse_error`, `PARSE_ERRORS` limitation and
`PARTIAL` status.

| Category | Support | Rules |
|---|---|---|
| Modules/packages | Full | file → dotted module; `__init__.py` |
| Functions/methods/classes | Full | qualified names, nested classes, async, decorators |
| Signature | Full | params, defaults (hashed), annotations, `*args`/`**kwargs` |
| Constants | Full | module-level assignments, value hash |
| Imports | Full | absolute, relative, aliases, `from ... import` |
| Calls | Local + module-qualified + class/method chains | no type inference |
| Inheritance | Single chain + multiple bases | method lookup walks bases |
| Attribute reads | Partial | resolved when the base is a module/class |
| Route declarations | Flask/FastAPI-style decorators | literal paths only |
| HTTP consumers | `requests`/`httpx`/session-style calls | literal URLs only |
| SQL | Literal statements in SQL-looking calls and `.sql` files | documented dialect subset |
| Configuration | `.env`, `.ini`, JSON/TOML configuration files, `Settings` classes | keys, not values |
| Events | `publish(...)` / `subscribe(...)` with literals | topic literal only |
| Tests | `unittest`/`pytest` conventions | file name, `test_` prefix |

### Not supported (explicit)

- dynamic/reflected calls, `getattr`, `importlib`, `eval`, `exec` → reported,
  never resolved;
- f-string/computed SQL and URLs → reported as dynamic;
- decorators that register handlers indirectly (plugin registries);
- metaclasses, descriptors, `__getattr__` providers;
- `*args` arity propagation beyond a recorded unresolved relation;
- type inference from annotations (annotations are recorded, not used to resolve).

### Coverage accounting

`butterfly coverage` reports, per run: `python_files`, `parsed_ok`,
`parse_failed`, `call_sites`, `call_edges`, `call_resolution_rate`,
`call_resolution_rate_excluding_local_receivers`, `reference_sites`,
`reference_edges`, `unresolved_total`, `unresolved_blocking`,
`unresolved_by_category`, `tests_detected`, `openapi_operations`,
`config_declarations`.

The two resolution rates exist because `local_binding` gaps are *not* missing
repository dependencies: a call on a parameter of unknown type is a limitation of
type inference, not a missing edge. Both are reported; neither is presented as an
accuracy score.

Measured on `fixtures/butterfly-commerce-lab` (21 analysed files, 19 Python):
`call_sites = 42`, `call_edges = 26` → 61.9% overall, 74.3% excluding local
receivers. The remaining gaps are one dynamic SQL statement, one dynamic API
consumer, two unresolved calls, and local receivers.

## SQL — adapter `sql@0.1.0` (implemented subset)

Supported dialect: a conservative SQLite/PostgreSQL common subset — `CREATE TABLE`,
`SELECT` (`FROM`, `JOIN`, select list, `WHERE`), `INSERT INTO ... (...) VALUES`,
`UPDATE ... SET`, `DELETE FROM`. Not supported: CTEs, subqueries in `FROM`,
`ALTER`/`DROP` semantics beyond `DROP`/`RENAME` detection in migrations,
procedural SQL, dynamic identifiers.

## OpenAPI — adapter `openapi@0.1.0` (implemented subset)

JSON documents only (YAML is detected and reported as unsupported rather than
guessed). Supported: `paths`, methods, `requestBody`/`parameters` required-ness,
response schema properties, removed operations, removed properties. Not supported:
`$ref` resolution across files, discriminators, `oneOf`/`anyOf` narrowing,
vendor extensions.

## Configuration — adapter `config@0.1.0` (implemented subset)

`.env`/`.env.*`, `*.ini`, `*.json`, `*.toml` configuration files and Python
`Settings`-style classes. Keys and locations only; **values are never stored in
reports**. Nested JSON is flattened with `.`; arrays are not indexed.

## Other languages

`fixtures` and tests confirm that files in other languages are discovered,
classified `unsupported`, counted in `UNSUPPORTED_LANGUAGES` when they are code,
and force `PARTIAL`. This is the honest behaviour: Butterfly does not claim to
analyse a language because it can see the file.

## Adding a language

1. Implement an extractor producing the same `FileFacts` shape (or extend it
   additively).
2. Implement resolution rules and register the language in
   `discovery.LANGUAGE_BY_EXTENSION` and `config` language validation.
3. Declare capabilities in this document: supported syntax, dependency
   categories, resolution rules, unsupported constructs, dynamic limitations,
   coverage metrics, verification fixtures.
4. Add fixtures for every supported category and a negative test for every
   unsupported construct that must stay unresolved.
5. Update `docs/ANALYSIS_CONTRACT.md` with the exact rules.

An adapter that resolves nothing and reports `PARTIAL` is compliant; one that
guesses to look complete is not.
