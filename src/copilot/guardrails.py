"""Guardrails for SQL written by the LLM.

The agent may only read. Every query must be a single SELECT/WITH statement, may not
touch files or system settings, and is wrapped in an outer LIMIT. This is one layer;
the other is that the only write the agent can make goes through draft_purchase_order,
which inserts a PENDING proposal that a human must approve.
"""

from __future__ import annotations

import re

MAX_ROWS = 200

_FORBIDDEN_KEYWORDS = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|copy|attach|detach|"
    r"pragma|install|load|export|import|call|set|reset|use|vacuum|optimize|checkpoint|refresh|"
    r"msck|cache|uncache|restore|clone|comment)\b",
    re.IGNORECASE,
)
# Functions that read files, URLs or the environment (DuckDB and Spark).
_FORBIDDEN_FUNCTIONS = re.compile(
    r"\b(read_\w+|\w+_scan|glob|getenv|sniff_csv|query_table|current_setting|ai_query|http_request|"
    r"java_method|reflect|secret)\s*\(",
    re.IGNORECASE,
)
# DuckDB can scan a file named directly in FROM: SELECT * FROM 'x.csv'
_FROM_LITERAL = re.compile(r"\b(from|join)\s*\(?\s*['\"`]", re.IGNORECASE)


class UnsafeSQLError(ValueError):
    """Raised when generated SQL breaks a guardrail. The message is shown to the LLM."""


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", " ", sql)


def validate_select(sql: str, max_rows: int = MAX_ROWS) -> str:
    """Return a safe, row-limited version of `sql`, or raise UnsafeSQLError."""
    if not sql or not sql.strip():
        raise UnsafeSQLError("Empty query.")
    cleaned = _strip_comments(sql).strip().rstrip(";").strip()
    no_strings = re.sub(r"'(?:[^']|'')*'", "''", cleaned)

    if ";" in no_strings:
        raise UnsafeSQLError("Only one statement is allowed.")
    if not re.match(r"^\s*(select|with)\b", no_strings, re.IGNORECASE):
        raise UnsafeSQLError("Only read-only SELECT or WITH queries are allowed.")
    if m := _FORBIDDEN_KEYWORDS.search(no_strings):
        raise UnsafeSQLError(f"Keyword '{m.group(1).upper()}' is not allowed; the agent is read-only.")
    if m := _FORBIDDEN_FUNCTIONS.search(no_strings):
        raise UnsafeSQLError(f"Function '{m.group(1)}' is not allowed.")
    if _FROM_LITERAL.search(cleaned):
        raise UnsafeSQLError("Query tables by name only; file paths and quoted sources are not allowed.")

    return f"SELECT * FROM (\n{cleaned}\n) AS agent_query LIMIT {int(max_rows) + 1}"
