import os
import re
import pyodbc
from mcp.server.fastmcp import FastMCP

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

DSN = os.environ.get("SQLANY_DSN")
UID = os.environ.get("SQLANY_UID")
PWD = os.environ.get("SQLANY_PWD")
MAX_ROWS = max(1, int(os.environ.get("SQLANY_MAX_ROWS", "200")))
QUERY_TIMEOUT = int(os.environ.get("SQLANY_QUERY_TIMEOUT", "30"))

if not DSN or not UID or not PWD:
    raise RuntimeError(
        "Missing environment variables: set SQLANY_DSN, SQLANY_UID and SQLANY_PWD "
        "(directly or via a .env file) before starting the server."
    )

mcp = FastMCP("sqlanywhere-readonly")

_CREDENTIAL_IN_TEXT = re.compile(r"\b(PWD|UID)=[^;'\"\s]*", re.IGNORECASE)
_SELECT_ONLY = re.compile(r"^\s*SELECT\s", re.IGNORECASE)
_FORBIDDEN_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|EXEC|EXECUTE|GRANT|REVOKE|MERGE)\b",
    re.IGNORECASE,
)


def _sanitize_error(exc: Exception) -> str:
    return _CREDENTIAL_IN_TEXT.sub(lambda m: f"{m.group(1)}=***", str(exc))


def _get_connection():
    conn_str = f"DSN={DSN};UID={UID};PWD={PWD}"
    conn = pyodbc.connect(conn_str, timeout=10)
    conn.timeout = QUERY_TIMEOUT
    return conn


@mcp.tool()
def list_tables(table_filter: str = "") -> str:
    """List the names of the user tables in the SQL Anywhere database.

    Args:
        table_filter: if set, only tables whose name contains this string are
                      returned (case-insensitive). Empty = all user tables.
    """
    query = """
        SELECT t.table_name
        FROM SYS.SYSTABLE t
        WHERE t.table_type = 'BASE'
          AND t.creator != 0
    """
    params = []
    if table_filter:
        query += " AND t.table_name LIKE ?"
        params.append(f"%{table_filter}%")
    query += " ORDER BY t.table_name"

    try:
        conn = _get_connection()
    except Exception as exc:
        return f"Database connection error: {_sanitize_error(exc)}"

    try:
        cur = conn.cursor()
        cur.execute(query, params)
        rows = cur.fetchall()
    except Exception as exc:
        return f"Error while reading metadata: {_sanitize_error(exc)}"
    finally:
        conn.close()

    if not rows:
        return (
            "No tables found (or the system views are not compatible with this "
            "SQL Anywhere version - see the README)."
        )

    return "\n".join(row[0] for row in rows)


@mcp.tool()
def describe_schema(table_filter: str = "") -> str:
    """List tables and columns of the SQL Anywhere database (metadata only).

    Args:
        table_filter: if set, only tables whose name contains this string are
                      returned (case-insensitive). Empty = all user tables.
    """
    query = """
        SELECT t.table_name, c.column_name, c.domain_name, c."nulls"
        FROM SYS.SYSTABLE t
        JOIN SYS.SYSCOLUMN c ON c.table_id = t.table_id
        WHERE t.table_type = 'BASE'
          AND t.creator != 0
    """
    params = []
    if table_filter:
        query += " AND t.table_name LIKE ?"
        params.append(f"%{table_filter}%")
    query += " ORDER BY t.table_name, c.column_id"

    try:
        conn = _get_connection()
    except Exception as exc:
        return f"Database connection error: {_sanitize_error(exc)}"

    try:
        cur = conn.cursor()
        cur.execute(query, params)
        rows = cur.fetchall()
    except Exception as exc:
        return f"Error while reading metadata: {_sanitize_error(exc)}"
    finally:
        conn.close()

    if not rows:
        return (
            "No tables found (or the system views are not compatible with this "
            "SQL Anywhere version - see the README)."
        )

    result_lines = []
    current_table = None
    for table_name, column_name, domain_name, nulls in rows:
        if table_name != current_table:
            result_lines.append(f"\nTable: {table_name}")
            current_table = table_name
        nullable = "NULL" if nulls == "Y" else "NOT NULL"
        result_lines.append(f"  - {column_name} ({domain_name}, {nullable})")

    return "\n".join(result_lines)


@mcp.tool()
def run_query(sql: str) -> str:
    """Run a read-only SELECT query and return the results.

    Only statements starting with SELECT are accepted, queries containing
    data/schema-modifying keywords are rejected, and results are capped at
    MAX_ROWS rows.

    Args:
        sql: the SELECT query to run.
    """
    if not sql or not sql.strip():
        return "Error: the query cannot be empty."

    if not _SELECT_ONLY.match(sql):
        return "Error: only queries starting with SELECT are accepted."

    if _FORBIDDEN_KEYWORDS.search(sql):
        return "Error: the query contains forbidden keywords (read-only access)."

    try:
        conn = _get_connection()
    except Exception as exc:
        return f"Database connection error: {_sanitize_error(exc)}"

    try:
        cur = conn.cursor()
        cur.execute(sql)
        columns = [d[0] for d in cur.description]
        rows = cur.fetchmany(MAX_ROWS)
        truncated = cur.fetchone() is not None
    except Exception as exc:
        return f"Error while running the query: {_sanitize_error(exc)}"
    finally:
        conn.close()

    if not rows:
        return "Query executed successfully, no rows returned."

    lines = [" | ".join(columns), "-" * 60]
    for row in rows:
        lines.append(" | ".join("NULL" if v is None else str(v) for v in row))

    if truncated:
        lines.append(f"\n[Result truncated to {MAX_ROWS} rows. Refine the query with more specific filters.]")

    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run()
