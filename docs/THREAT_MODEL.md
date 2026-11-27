# Threat model

Butterfly analyses repositories it does not trust. This document states the assets,
the adversaries, the mitigations that exist in the current code, and the residual
risks. Anything not mitigated is listed as residual — not omitted.

## 1. Assets

| Asset | Why it matters |
|---|---|
| The analysed repository's contents | may be proprietary or contain secrets |
| The user's Git state (refs, index, working tree) | analysis must never corrupt work |
| The user's machine (CPU, memory, disk) | hostile input must not exhaust it |
| Report output | may be committed to CI logs and shared |
| The analysis result itself | a wrong "safe" verdict is the worst outcome |
| Butterfly's own cache/index | corruptible, must never become truth |

## 2. Adversaries and hostile inputs

1. A malicious repository (crafted paths, symlinks, junctions, huge files,
   non-UTF-8 bytes, deeply nested syntax, adversarial SQL/OpenAPI/config).
2. A malicious Git configuration (hooks, fsmonitor, external diff, pager,
   aliases, `.git/config` include directives).
3. A malicious or corrupted cache/index file placed in `.butterfly/`.
4. Prompt injection embedded in source comments, docstrings or configuration
   values (Butterfly does not use an LLM, so this cannot redirect the tool; it can
   still reach a human reader through report excerpts — mitigated by never
   including source excerpts, only paths, lines and identifiers).
5. A supply chain attacker (dependencies, CI actions, distribution channel).
6. A local attacker with write access to the repository (out of scope: they can
   already change the code being analysed).

## 3. Mitigations present in the code

### No code execution
Python sources are parsed with `ast.parse` and never imported, compiled to
bytecode and executed, or `exec`'d. SQL is never executed. Test suites are never
run. Migrations are never applied. There is no subprocess call that names the
repository's own tooling.

`tests/test_security.py::NoExecutionTests` asserts that analysing a fixture whose
module writes a sentinel file at import time does not create that file.

### Git is read-only plumbing with fixed argv
`gitutil.py` builds argv from a fixed template with `--no-optional-locks`,
`-c core.fsmonitor=false`, `-c core.hooksPath=<os.devnull>`, `-c diff.external=`,
and the only variable parts are the subcommand and a **validated** ref/object name
(regex `^[A-Za-z0-9._/@{}~^:-]{1,200}$`, rejected if it starts with `-`).
No `shell=True` anywhere. No `git checkout`, `reset`, `clean`, `apply`, `stash`,
`fetch` or `push` is invoked.

Blob reads use `git cat-file --batch` on the snapshot's own tree, not the working
tree, so analysis of a committed revision reads exactly that revision.

`tests/test_security.py::GitSafetyTests` compares `git status --porcelain=v1` and
a hash of every tracked file before and after analysis, and asserts the config's
hooks path was never executed.

### Path containment
- Analysis roots are validated: absolute paths, drive-letter paths, leading `/`
  or `\` and any `..` component are rejected at configuration load
  (`ConfigError`, exit 2).
- Discovery walks with an explicit stack from the root and refuses any entry whose
  resolved real path is not inside the resolved root (symlink/junction escape).
- Symlinks are not followed unless `follow_symlinks` is explicitly true, and even
  then the containment check still applies.
- Repository-relative POSIX paths are stored; no absolute path appears in a node
  id, an edge id or a report field.

### Bounded resources
| Limit | Default | Enforced by |
|---|---|---|
| file size | 2 MB (`max_file_bytes`) | discovery classification `too_large` |
| file count | 200 000 (`max_files`) | discovery stops and reports truncation |
| traversal depth | 8 | every BFS carries `max_depth` |
| traversal nodes | 2 000 | every BFS carries `max_nodes` |
| findings | `--max-findings` / default cap | impact result cap, reported |
| unresolved records | 5 000 | resolver overflow counter, reported |
| DOT export | `--max-nodes` (default 5 000) | exporter truncation note |
| recursion | none — no recursive descent on user data deeper than the AST | `ast` itself; Tarjan and traversals are iterative |

Deeply nested Python syntax is rejected by the interpreter's own parser
(`RecursionError` is caught and reported as a parse error, never a crash —
`tests/test_security.py` covers pathological input).

### Cache and index integrity
`store.py` opens SQLite with an explicit `user_version` check, catches
`sqlite3.DatabaseError`, discards and recreates the cache on any structural
failure, and never trusts a row whose file hash or adapter version differs. A
corrupt cache is a rebuild, not an error the user must fix. The index loader
validates enum values and schema version and treats a mismatch as "no index".

### Report hygiene and bounded slicing
Reports contain paths, line numbers, entity names, rule ids and verdicts. They do
not contain raw configuration secrets, environment values, or full file contents.
`sanitize()` strips control characters and caps identifiers so a hostile identifier
cannot corrupt a terminal. `butterfly slice` only includes source snippets when
explicitly requested with `--include-source`, restricts reads via path containment,
clamps context lines (0–12), and scrubs credential/token patterns via `redact_secrets()`.

### Isolated TypeScript/JavaScript parser backend
When `typescript` or `javascript` extraction is enabled and Node with
`typescript@5` is installed in an isolated backend directory (`.butterfly-backends/ts/`,
`~/.butterfly/backends/ts/`, or `BUTTERFLY_TS_BACKEND`),
`_ts_extractor.cjs` uses a synthetic `ts.CompilerHost` backed by JSON-transferred file
contents from Butterfly's snapshot. Target JavaScript/TypeScript code is never
executed, imported, or passed to `eval`/`require`; `tsconfig` plugins and compiler
execution hooks are ignored. Prototype-key identifiers (`constructor`, `toString`) use
null-prototype dictionaries (`Object.create(null)`), and batch targets are bounded per chunk.

### Runtime evidence, multi-repo workspace, and architecture validation
- `evidence.py` enforces a 16 MiB file limit, 50,000-record cap, and iterative 32-level
  JSON depth cap; rejects path traversal (`..`) and out-of-root absolute paths; redacts
  credential attributes (`[REDACTED]`); and quarantines `STALE`/`REJECTED`/`UNVERIFIED`
  artifacts from authoritative fusion.
- `workspace.py` validates `.butterfly-workspace.json` strictly, enforces relative path
  containment (`is_within(workspace_root, repo_path)`), isolates symbols under
  `<repo_id>::<qualname>`, and marks missing required repositories `PARTIAL` (`exit 4`
  under `--strict`).
- `architecture.py` evaluates declarative `.butterfly/architecture.json` selectors with
  strict schema checks and prefix/component matching only (zero `eval`/`exec` or
  backtracking regex execution).

### CI permissions
The provided workflows use `permissions: contents: read`, never run untrusted
pull-request code in a privileged context, and pin all `uses:` action references to
40-character commit SHAs (`actions/checkout`, `actions/setup-python`,
`actions/upload-artifact`, `github/codeql-action/upload-sarif`).

## 4. Residual risks (known, not hidden)

1. **Denial of service by legitimate size.** A 200 000-file repository at the
   configured caps will take a long time and a lot of memory. The caps bound it,
   but the defaults are generous.
2. **SQLite cache poisoning by a local writer.** An attacker who can write
   `.butterfly/cache.sqlite3` can influence *facts* for files whose hash matches.
   Because resolution is recomputed and the row is keyed by content hash and
   `ADAPTER_VERSION`, the impact is limited to lying about facts for bytes the attacker
   can already write. There is no signature.
3. **Git configuration reads.** `git` itself may read the repository's
   `.git/config`, which could include `include.path` directives pointing at other
   files. Butterfly disables hooks, fsmonitor and external diff, but does not
   sandbox Git entirely.
4. **Linux/macOS CI execution (`B-06`).** Workflows have SHA-pinned actions and
   security permissions configured, but have not executed on hosted Linux/macOS
   runners without a remote Git push.
5. **Dependency audit surface**: core runtime dependencies = `0` third-party Python
   packages; optional JS/TS parsing depends on Node + `typescript@5.9.3` (Apache-2.0)
   inside an isolated directory.

## 5. Security-relevant test coverage

| Property | Test |
|---|---|
| no code execution | `test_security.NoExecutionTests` |
| Git state untouched | `test_security.GitSafetyTests` |
| roots cannot escape | `test_security.PathContainmentTests` |
| symlink escape refused | `test_security.PathContainmentTests` (skipped where the OS forbids symlink creation) |
| Windows UNC / drive-relative / tsconfig plugins / nested URL secrets | `test_security.Phase8SecurityRedTeamTests` |
| secrets never in reports | `test_security.SecretHygieneTests` |
| hostile paths / long names / unicode | `test_security.PathContainmentTests`, `test_scenarios` |
| corrupt cache recovery | `test_store.CorruptionTests` |
| bounded traversal | `test_graph_algorithms`, `test_properties` |

## 6. Reporting a vulnerability

See `SECURITY.md`. Do not open a public issue for a security defect.
