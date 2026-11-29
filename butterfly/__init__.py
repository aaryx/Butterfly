"""Butterfly - software change intelligence.

Butterfly answers, for a proposed change: what changed semantically, what depends
on it, what the likely consequences are, what evidence supports each claim, what
is unknown, and what a developer should verify before merging.

The engine is deliberately conservative: an unresolved relationship is reported
as unresolved, never silently treated as safe or as a confirmed dependency.
"""

from __future__ import annotations

__version__ = "0.5.0b2"

#: Version of the graph/analysis serialisation contract. Bumped whenever the
#: persisted or emitted shape changes incompatibly.
ANALYSIS_SCHEMA_VERSION = 1

#: Version of the per-language extraction adapter. Participates in cache keys,
#: so improving an adapter invalidates cached facts instead of silently
#: producing mixed-version analysis.
ADAPTER_VERSION = "0.5.1"

__all__ = ["__version__", "ANALYSIS_SCHEMA_VERSION", "ADAPTER_VERSION"]
