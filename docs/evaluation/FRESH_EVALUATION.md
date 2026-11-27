# Fresh Independent Holdout Evaluation Report (Mission 5 Phase 2)

Evaluated strictly after freezing ground-truth manifests and SHA-256 digests (`docs/evaluation/fresh_corpus_manifest.json`), completely outside the Mission 3–4 calibration/holdout repositories (`requests`, `click`, `httpx`, `flask`, `fastapi`, `zod`, `commander`, `got`, `hono`).

Repository clones live read-only under `.eval-corpus/fresh/` (`.gitignore`d). Analyzed code was **never executed**; historical commits were inspected via read-only Git plumbing.

## 1. Corpus & Frozen Digest Integrity

- Harness: `benchmarks/eval_fresh.py` (`verify_frozen_digests()`)
- Ground truth files:
  - `docs/evaluation/fresh_call_site_labels.json` (`555` sites: `269` Python, `286` TS/JS)
  - `docs/evaluation/fresh_change_scenarios.json` (`116` historical commits: `34` Python, `82` TS/JS)
  - `docs/evaluation/fresh_corpus_manifest.json`

| Repository | Upstream URL | License | Language(s) | Roots | Labeled Sites | Commits Evaluated |
|---|---|---|---|---|---|---|
| `jinja` | `https://github.com/pallets/jinja` | BSD-3-Clause | `python` | `src` | 135 | 17 |
| `anyio` | `https://github.com/agronholm/anyio` | MIT | `python` | `src` | 134 | 17 |
| `ky` | `https://github.com/sindresorhus/ky` | MIT | `typescript` | `source` | 65 | 16 |
| `ufo` | `https://github.com/unjs/ufo` | MIT | `typescript` | `src` | 60 | 17 |
| `immer` | `https://github.com/immerjs/immer` | MIT | `typescript` | `src` | 65 | 17 |
| `ofetch` | `https://github.com/unjs/ofetch` | MIT | `typescript` | `src` | 40 | 15 |
| `marked` | `https://github.com/markedjs/marked` | MIT | `typescript`, `javascript` | `src` | 56 | 17 |

## 2. Call-Site & Reference Classification Results (`n = 555`)

Command run:
`.\.venv\Scripts\python.exe benchmarks/eval_fresh.py --sites-only`

| Split / Language | Sites | TP | FP | FN | TN | Precision | Recall | F1 | Exact Category/Target Acc | Over-claims on Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Python** (`jinja` + `anyio`) | 269 | 174 | 6 | 16 | 79 | **0.9667** | **0.9158** | **0.9405** | 0.9405 | **0 / 39** |
| **TypeScript / JS** (`ky`, `ufo`, `immer`, `ofetch`, `marked`) | 286 | 196 | 7 | 7 | 83 | **0.9655** | **0.9655** | **0.9655** | 0.9755 | **0 / 50** |
| **Overall** | **555** | **370** | **13** | **23** | **162** | **0.9661** | **0.9415** | **0.9536** | **0.9586** | **0 / 89** |

> *Counting note:* `TP + FP + FN + TN` (`568` overall vs `555` sites) exceeds `Sites` by `13` because `eval_fresh.py` increments both `FP` and `FN` when an `internal` call resolves to a wrong internal target rather than remaining unresolved.

Per-repository breakdown (`benchmarks/eval_fresh.py --sites-only --json`):

- `immer`: `65` sites (`45` internal, `20` non-internal) -> Precision `1.0000`, Recall `1.0000`, F1 `1.0000`, `unkFP = 0/10`
- `ky`: `65` sites (`45` internal, `20` non-internal) -> Precision `1.0000`, Recall `1.0000`, F1 `1.0000`, `unkFP = 0/10`
- `marked`: `56` sites (`45` internal, `11` non-internal) -> Precision `1.0000`, Recall `1.0000`, F1 `1.0000`, `unkFP = 0/10`
- `jinja`: `135` sites (`95` internal, `40` non-internal) -> Precision `0.9895`, Recall `0.9895`, F1 `0.9895`, `unkFP = 0/20`
- `ufo`: `60` sites -> Precision `0.9333`, Recall `0.9333`, F1 `0.9333`, `unkFP = 0/10`
- `ofetch`: `40` sites -> Precision `0.8261`, Recall `0.8261`, F1 `0.8261`, `unkFP = 0/10`
- `anyio`: `134` sites (`95` internal, `39` non-internal) -> Precision `0.9412`, Recall `0.8421`, F1 `0.8889`, `unkFP = 0/19`

### Error & Methodology Notes
1. **Unresolved Soundness:** Across all `89` ground-truth dynamic/callback/interface/untyped `unresolved` call sites (`39` Python, `50` TS/JS), Butterfly produced **0 false internal edges (`0/89`)**.
2. **Remaining Python FN patterns (`anyio`):** Primarily module-level `__getattr__` lazy imports (`install_lazy_importer`, `RunVar`) and internal runtime wrappers where static local resolution stays conservative rather than guessing.
3. **Remaining TS/JS FN patterns (`ufo`, `ofetch`):** Calls inside inline arrow callbacks (`callHooks`, `decode`) where edge attribution was recorded on the enclosing named function rather than the harness `src` string.
4. **Automated ground-truth limitation:** Site labels were generated independently of `butterfly.*` using Python stdlib `ast` and TypeScript compiler AST (`typescript@5.9.3`), followed by automated validation (`0` malformed target identifiers) and stratified source-line spot-checking. One post-freeze harness correction was made to `benchmarks/eval_fresh.py::_site_prediction` (never altering any frozen label file or digest) to prevent leaf-name collisions like `draftLocations.get` (`WeakMap.get`) matching an unrelated module function `common.get` when Butterfly itself had already kept `draftLocations.get` unresolved.

## 3. Historical Git Commit Change Scenarios (`n = 116`)

Command run:
`.\.venv\Scripts\python.exe benchmarks/eval_fresh.py`

| Language | Scenarios | Semantic Change Accuracy | Non-Source Commit Cleanliness | Mean Changed-File Recall | Evidence Path Validity | Parse Errors | Mean Latency / Scenario |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Python** (`jinja`, `anyio`) | 34 | 0.9118 | 5 / 8 | 0.8922 | 1.0000 | 0 | 2.533 s |
| **TypeScript / JS** (`ky`, `ufo`, `immer`, `ofetch`, `marked`) | 82 | 0.8293 | 14 / 19 | 0.7744 | 1.0000 | 0 | 3.131 s |
| **Overall** | **116** | **0.8534** | **19 / 27** | **0.8089** | **1.0000** | **0** | **2.956 s** |

### Scenario Caveat
- Non-source commit labels (`expected_semantic_change = false`) were derived strictly from whether paths under `analysis_roots` changed; however, Butterfly intentionally treats `package.json`, `pyproject.toml`, config files, and test files as semantic config/test entities when present in `Config`, explaining why 8 of the 27 non-src-root commits emitted legitimate config/manifest change records (`19/27`).
- Every generated impact finding across all `116` real-world commits had `100%` valid evidence paths (`evPath = 1.0000`) and `0` parse errors.
