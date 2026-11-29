# Security policy

## Supported versions

| Version | Supported |
|---|---|
| `0.5.0b2` (`0.5.x`) | yes (public beta candidate; bug fixes & security fixes) |
| `< 0.5` | no (superseded alpha/beta series) |

## Reporting a vulnerability

Do **not** open a public issue. Report privately:

- Open a private security advisory on the hosting platform, or
- contact the maintainer listed in the repository metadata.

Include: version, platform, the offending repository shape or fixture (or a minimal
reproduction), the command, the observed behaviour, and the impact you believe it
has. A minimal reproduction matters more than a narrative.

Expected handling: acknowledgement, then a triage decision (confirmed / not a
security issue / out of scope for the documented threat model), then a fix with a
regression test, then a CHANGELOG entry under "Security". No timeline is promised
for an alpha project; the intent is to respond rather than to guarantee an SLA.

## What Butterfly guarantees (and what it does not)

Guarantees that are tested (`tests/test_security.py`):

1. Analysing a repository never executes its code (no imports, no `eval`, no test
   runs, no migrations).
2. Git is used read-only with a fixed argument template; hooks, fsmonitor and
   external diff drivers are disabled; no checkout/reset/clean/apply/stash/fetch.
3. Analysis roots cannot escape the repository (absolute, drive-relative and `..`
   roots are rejected; symlinks/junctions are not followed by default).
4. Reports never contain configuration values or secret literals, only key names,
   paths and line numbers.
5. Every traversal is bounded and reports truncation; file size and count are
   capped.
6. The cache is disposable: corruption is detected and rebuilt, never trusted.

Not guaranteed (see `docs/THREAT_MODEL.md` §4):

- resistance to a local attacker who can already write the repository or the
  `.butterfly/` cache;
- protection against terminal escape sequences beyond control-character stripping
  (bidi/format characters are not normalised);
- a complete Git sandbox (`git` still reads the repository's own config);
- cryptographic artifact signatures (Sigstore/GPG signing is not yet enabled; SHA-256 checksums, build provenance manifests, SHA-pinned CI actions, and CycloneDX 1.5 SBOM `docs/sbom.cdx.json` are produced).

**No claim of "zero vulnerabilities" is made.** The dependency surface is zero
runtime packages plus CPython and Git, which is a statement about the surface, not
about the implementation.

## Secrets

Butterfly never needs credentials and never reads `.env` *values* into output — it
reads key names. If you find a path where a value reaches a report, that is a
security defect: report it privately with the fixture that reproduces it.

## Scope

In scope: the analyser, CLI, cache, report renderers, and the documented threat
model. Out of scope: vulnerabilities in Git or CPython themselves (report those
upstream), and the risks of running Butterfly against a repository you do not trust
with your filesystem layout beyond the documented containment guarantees.
