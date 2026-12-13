"""Compare production authentication records without writing or logging values."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from urllib.parse import urlsplit

import psycopg2
from psycopg2 import sql


DATABASES = {
    "SOURCE": ("dpg-d7p6hvn7f7vs73dlgd40-a", "aksje_paper_db"),
    "DESTINATION": ("dpg-dce80a6gekts73au205g-a", "aksje_pr234_compact_5gb_20261211"),
}
TABLES = {"app_users": "username", "app_auth_sessions": "token_hash",
          "app_remember_tokens": "token"}


def inventory(side, *, live_binding=False):
    dsn = os.environ[f"TRANSFER_{side}_DATABASE_URL"]
    host, expected_db = DATABASES["DESTINATION" if live_binding else side]
    url = urlsplit(dsn)
    if url.hostname != host or url.path != "/" + expected_db:
        raise ValueError("Unexpected Render database identity")
    tables = {}
    with closing(psycopg2.connect(dsn, connect_timeout=6, sslmode="require",
                                  application_name="auth-cutover-readonly")) as conn:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ")
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='10s'")
            cur.execute("SELECT current_database()")
            if cur.fetchone()[0] != expected_db:
                raise ValueError("Connected to an unexpected database")
            for table, key in TABLES.items():
                cur.execute(sql.SQL("SELECT to_jsonb(t) FROM public.{} AS t LIMIT 10001")
                            .format(sql.Identifier(table)))
                rows = [row[0] for row in cur.fetchall()]
                if len(rows) > 10000:
                    raise ValueError("Authentication inventory exceeds its audit limit")
                tables[table] = {row[key]: row for row in rows}
                if len(tables[table]) != len(rows):
                    raise ValueError("Unexpected duplicate authentication identity")
    return tables


def authorization_bearing(row, users, now):
    if row.get("revoked"):
        return False
    if row.get("username") and row.get("session_version") is not None:
        user = users.get(row["username"])
        if not user or not user.get("active") or user.get("session_version") != row["session_version"]:
            return False
    try:
        expiry = datetime.fromisoformat(row["expires"])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return expiry >= now
    except (KeyError, TypeError, ValueError):
        return True


def main():
    live_binding = os.getenv("REPORT_DATABASE_BINDING") == "true"
    old, new = inventory("SOURCE", live_binding=live_binding), inventory("DESTINATION")
    results = {}
    now = datetime.now(timezone.utc)
    for table in TABLES:
        left, right = old[table], new[table]
        missing = left.keys() - right.keys()
        changed = {key for key in left.keys() & right.keys() if left[key] != right[key]}
        effective = changed | missing
        if table != "app_users":
            effective = {key for key in effective if authorization_bearing(left[key], old["app_users"], now)}
        results[table] = {"old_count": len(left), "new_count": len(right),
                          "old_only": len(missing), "new_only": len(right.keys() - left.keys()),
                          "changed": len(changed), "old_effective_differences": len(effective)}
    ready = all(row["old_effective_differences"] == 0 for row in results.values())
    if live_binding:
        print(json.dumps({"audit": "report-database-binding",
                          "resource_id": DATABASES["DESTINATION"][0],
                          "both_connections_read_only_ok": bool(new["app_users"]) and ready,
                          "user_count": len(new["app_users"])}), flush=True)
        return 0 if ready and new["app_users"] else 1
    print(json.dumps({"audit": "auth-cutover", "ready": ready, "tables": results}), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps({"audit": "auth-cutover-error", "type": type(error).__name__}), flush=True)
        raise SystemExit(1) from None
