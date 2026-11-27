"""Minimal database helper used by the services."""
from __future__ import annotations

import sqlite3


def get_connection(path="commerce.db"):
    """Open a connection to the configured database."""
    return sqlite3.connect(path)


def execute(connection, statement, parameters=()):
    """Execute one statement and return the cursor."""
    if connection is None:
        connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(statement, parameters)
    return cursor
