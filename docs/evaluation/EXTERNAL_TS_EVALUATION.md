# External TypeScript/JavaScript Empirical Evaluation Report

This document records Butterfly's independent empirical evaluation over real
public open-source TypeScript and JavaScript repositories cloned read-only under
`.eval-corpus/ts/` (never executed, excluded from Git and packaging).

All Mission 3 Python external measurements
(`benchmarks/eval_external.py`, `docs/evaluation/EXTERNAL_EVALUATION.md`) are
preserved untouched.

## 1. Frozen Corpus & Provenance

| Repository | URL | License | Pinned HEAD SHA | Scope | Role |
|---|---|---|---|---|---|
| `zod` | `https://github.com/colinhacks/zod` | MIT | `d40c329910436e528d3c26cb1b9179e05abebf05` | `packages/zod/src` (call sites) / `packages` (scenarios) | Calibration |
| `commander` | `https://github.com/tj/commander.js` | MIT | `a5a7dc084d4d2b7932e85ca049c5204e50a2c721` | `lib` (`js` + `ts`) | Calibration |
| `got` | `https://github.com/sindresorhus/got` | MIT | `c196ad006b5c5c21717bafb93a384e68d2f33998` | `source` | Locked Held-Out |
| `hono` | `https://github.com/honojs/hono` | MIT | `717dc17cb80bff270ddc557614fe3c3e1b916a1f` | `src` | Locked Held-Out |

Frozen SHA-256 dataset digests verified against `docs/evaluation/`:

- `external_ts_corpus_manifest.json`: `31d5a2ce71fae94e7939da0d76c46c0286bbecf74d8ad396318b64e27878602c`
- `external_ts_call_site_labels.json`: `cc1838dd5c427791f288441262774cc4d75bac6f7c97fbf5cd33e48b8438d78e`
- `external_ts_change_scenarios.json`: `483e45e92f38568cc7a4ab4b3b13e8a844fd454f0c6932bbc763251a8caf4a62`

Zero rule tuning was performed against the locked held-out split (`got`, `hono`).
During pre-evaluation smoke indexing on `colinhacks/zod`, two real engineering
defects were uncovered and fixed across the TS adapter (`DEF-0035`: `Object.create(null)`
for identifier maps containing `constructor`/`toString`/`valueOf`; and bounded
batch chunking `max_batch_targets = 35` so multi-hundred-file TS repositories
stay below stdout buffer caps). During 51-commit evaluation, `DEF-0036` was
discovered and fixed so `_extract_ts_js` reuses `FactCache` keyed by
`(content_hash, tsconfig + file-tree digest)`.

## 2. Independent Call-Site Evaluation (367 Verified Sites)

Ground-truth labels were extracted directly from source files via raw AST and
declaration matching without invoking Butterfly (`calibration` = 177 sites:
`zod` 95, `commander` 82; `held_out` = 190 sites: `got` 95, `hono` 95).

| Split | n | TP | FP | FN | TN | Internal Precision | Internal Recall | Internal F1 | Exact Category/Target Acc | Candidate-Set Recall | Unresolved Over-claim FP |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `calibration` | 177 | 98 | 8 | 52 | 27 | `0.9245` | `0.6533` | `0.7656` | `0.6102` | `0.7200` | `0 / 27` |
| `held_out` | 190 | 120 | 7 | 30 | 40 | `0.9449` | `0.8000` | `0.8664` | `0.7421` | `0.8533` | `0 / 40` |
| `overall` | 367 | 218 | 15 | 82 | 67 | `0.9356` | `0.7267` | `0.8180` | `0.6785` | `0.7867` | `0 / 67` |

Full-repo TS/JS indexing measurements (via isolated non-executing TypeScript Compiler API subprocess, `0` parse errors on every repository):

| Repository | Latency (s) | Analyzed Files | Nodes | Edges | Parse Errors | Call Resolution Rate | Blocking Unresolved |
|---|---|---|---|---|---|---|---|
| `commander` | `4.914` | `181` | `2124` | `4063` | `0` | `0.2735` | `3019` |
| `got` | `9.489` | `181` | `4545` | `9091` | `0` | `0.1510` | `3681` |
| `hono` | `22.092` | `517` | `7722` | `12177` | `0` | `0.1571` | `3581` |
| `zod` | `16.648` | `338` | `7145` | `11080` | `0` | `0.0987` | `3236` |

## 3. Historical Git-Commit Scenarios (51 Real Commits)

Evaluated across `base_sha..head_sha` using read-only Git snapshots and temporary
per-repository `FactCache` stores (`calibration` = 23: `zod` 12, `commander` 11;
`held_out` = 28: `got` 14, `hono` 14):

| Split | n | Semantic Accuracy | No-Op Clean | Changed-File Recall | Evidence-Path Validity | Total Parse Errors | Mean Findings | Mean Latency |
|---|---|---|---|---|---|---|---|---|
| `calibration` | 23 | `0.9565` | `2 / 3` | `0.9565` | `1.0000` | `0` | `171.09` | `10.996s` |
| `held_out` | 28 | `1.0000` | `4 / 4` | `0.9821` | `1.0000` | `0` | `59.57` | `5.855s` |
| `overall` | 51 | `0.9804` | `6 / 7` | `0.9706` | `1.0000` | `0` | `109.86` | `8.173s` |

Key empirical takeaways:
1. Across all `67` negative/dynamic unresolved call sites (`27` calibration + `40` held-out), Butterfly produced **`0` false promotions** (`overclaim_fp_on_unresolved = 0`).
2. Every non-root finding across all `51` commits carried valid evidence provenance (`evidence_path_validity = 1.0000`) with **`0` parse errors**.
3. The single `calibration` no-op miss (`zod-e32e0883`) genuinely added a new TypeScript route module (`packages/docs/app/sitemap.ts`) under the configured `roots=["packages"]` workspace path in a docs commit; frozen ground truth was preserved untouched.
4. All measurements are reproducible offline via `.\.venv\Scripts\python.exe benchmarks\eval_ts_external.py --json`.

