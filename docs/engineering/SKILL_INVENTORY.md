# Skill inventory

Measured in the repository workspace on 2026-11-27 by scanning the two installed
directories and `skills-lock.json`.

## 1. What is installed

| Location | Directories | With a valid `SKILL.md` | Install mode |
|---|---|---|---|
| `skills/` | 140 | 140 | copies |
| `.agents/skills/` | 140 | 140 | copies |

- The two trees contain **exactly the same 140 skill names** (set difference is
  empty in both directions); `.agents/skills/` is the workspace discovery path, and
  `skills/` is the original inventory location.
- Every `SKILL.md` starts with a YAML frontmatter block containing both `name` and
  `description`; 0 frontmatter defects were found.
- `skills-lock.json` is version 2 and pins 140 skills with source, commit SHA,
  `skillPath`, `computedHash` and `installMode: copy`. Nothing is symlinked, so
  removing either directory is reversible and cannot break the other.

### Sources (from the lockfile)

| Upstream repository | Skills |
|---|---|
| `trailofbits/skills` | 97 |
| `betterlmy/agent-skills` | 21 |
| `obra/superpowers` | 15 |
| `rolandbrecht/agent-skills` | 4 |
| `anthropics/skills` | 1 |
| `apollographql/skills` | 1 |
| `vercel-labs/skills` | 1 |

The mission's headline number (140 local, 31 global, 171 unique) could not be
verified for the external global library (the external path was not inspected: it is
outside this workspace and no path was authorised). The local inventory is 140 and
is what this document measures.

## 2. Discovery question (Phase 0 requirement)

The mission asks whether a directory named `skills/` is automatically discovered by
the agent environment. That could not be verified here: the vendor documentation
URL supplied in the mission (`antigravity.google/docs/skills`) did not return
verifiable content in this environment, and the agent runtime's own discovery rules
are not inspectable from inside the workspace.

Professional handling: **keep both layouts**, because `.agents/skills/` is the
workspace convention used by agent tooling and `skills/` preserves the original
inventory; both are copies, so a future decision to keep only one is a deletion,
not a migration. Recorded as BLOCKER B-03 (research gap), not as a verified fact.

## 3. Skills unusable in this environment

Usability was assessed by reading each skill's stated prerequisites against
`TOOLCHAIN.md`. "Unusable" means the skill's core procedure cannot be executed
here; the skill is still readable for its methodology.

| Skill | Blocking prerequisite | Workaround used |
|---|---|---|
| `cargo-fuzz`, `aflpp`, `atheris`, `address-sanitizer`, `libfuzzer`, `fuzzing-dictionary`, `fuzzing-obstacles`, `harness-writing` | fuzzers / sanitizers not installed | fuzz gate NOT_EXECUTED; adversarial fixtures used instead |
| `codeql` | CodeQL CLI + database build | threat model + manual review |
| `semgrep`, `semgrep-rule-creator` | Semgrep binary | rules written as graph rules instead |
| `mutation-testing`, `genotoxic` | mutation tool + (genotoxic) Trailmark install | manual mutation analysis recorded as NOT_EXECUTED |
| `c-review`, `cairo-vulnerability-scanner`, `algorand-vulnerability-scanner`, `solana-*`, `vyper-*`, `chrome-mcp-troubleshooting`, `burpsuite-project-parser` | out of scope (C/Solidity/Chain/browser targets) | not applicable |
| `gh-cli`, `commit`, `finishing-a-development-branch`, `pr-improver` | require a Git remote / GitHub auth; workspace is not a Git repository | workflows written, not executed |
| `using-git-worktrees`, `dispatching-parallel-agents`, `subagent-driven-development` | require a Git checkout and/or a subagent runtime | responsibilities executed sequentially |
| `tavily-web` | API key / network authorisation | not used; `web_search`/`read_url` used instead |
| `trailmark`, `trailmark-*`, `ast-grep`, `codegraph` (tool-backed variants) | the named tools are not installed | the *methodology* informed `docs/research/PRIOR_ART.md` and the graph design; no tool was executed |
| `design`, `brand`, `impeccable`, `taste-skill` | visual design surface (Butterfly is a CLI) | terminal information hierarchy only |

Not attempted at all: any skill whose instructions include executing third-party
scripts from the skill directory. No skill script was run in this session; skills
were used as methodology checklists.

## 4. Duplicate and overlapping functionality

Documented conflicts and the resolution rule used:

| Overlap | Skills | Resolution |
|---|---|---|
| Skill authoring | `skill-creator`, `writing-skills`, `skill-engineer`, `skill-improver` | `skill-creator` for structure, `skill-engineer` for validation; no skill was generated in the end (see §6) |
| Planning | `writing-plans`, `executing-plans`, `brainstorming` | `writing-plans` for the plan, `executing-plans` for the loop |
| Review | `requesting-code-review`, `receiving-code-review`, `second-opinion`, `differential-review`, `code-review-skill`, `rust-review` | one reviewer role per pass, recorded in the excellence report |
| Static analysis | `ast-code-graph`, `codegraph`, `codeql`, `semgrep`, `trailmark*` | methodology only (tools absent) |
| Testing | `test-driven-development`, `property-based-testing`, `mutation-testing`, `coverage-analysis` | TDD + property tests executed; mutation/coverage tooling absent |
| Git workflow | `commit`, `finishing-a-development-branch`, `using-git-worktrees` | not executable (no Git repo / no remote) |

Identical names in `skills/` and `.agents/skills/` are **not** duplicates of
different versions: both are copies of the same lockfile entries with the same
`computedHash`.

## 5. Security-sensitive skill content

Several skills (Trail of Bits plugins) describe running external binaries, fuzzing
targets, or parsing hostile artefacts. Policy applied in this session:

1. No script shipped inside a skill was executed.
2. No skill was allowed to override the mission's rules (e.g. a skill suggesting
   `eval`, networked tools or dependency installation was not followed).
3. Skill text is treated as untrusted input; where it conflicted with the mission
   (e.g. "install X"), the mission won.

## 6. Custom skills (Phase 28)

The mission allows custom skills for genuine capability gaps. After the audit, the
gap that mattered was **project-specific invariants** that no installed skill
encodes: edge direction and non-propagation of containment, the unresolved ledger,
the facts-only cache invariant, and the "PARTIAL never passes" rule. Three concise
skills were created rather than twelve overlapping ones:

- `.agents/skills/butterfly-graph-invariants/SKILL.md`
- `.agents/skills/butterfly-consequence-evidence/SKILL.md`
- `.agents/skills/butterfly-uncertainty-policy/SKILL.md`

They contain purpose, activation conditions, inputs, invariants, failure modes,
security notes, testing expectations and acceptance criteria, and they point at
the authoritative docs instead of duplicating them. They were written as text only
(no scripts), so nothing executable was added to the discovery path.
