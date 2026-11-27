# butterfly-commerce-lab

A self-contained, executable-by-Butterfly-only fixture repository used by the
acceptance suite. Nothing here is imported or run by the analyser: Butterfly
reads it as bytes and parses it.

Layers represented:

- HTTP entry points (`app/api.py`, `app/http.py`)
- Services (`app/services/*.py`)
- Persistence (`app/db.py`, `app/services/*` SQL literals)
- Schema (`migrations/001_init.sql`)
- Configuration (`app/config.py`, `app/settings/*`)
- Events (`app/events.py`, publisher in `orders.py`, consumer in `workers/payment_worker.py`)
- Declared business workflow (`.butterfly/workflows.json`)
- Tests (`tests/`)

Change scenarios live in `scenarios/<name>/overlay/`; a `DELETE` file lists
repository-relative paths to remove. Tests build a temporary Git repository from
the base tree, commit it, apply an overlay, and commit the result, so every
scenario is a real two-commit history.
