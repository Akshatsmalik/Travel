"""Create the planner tables on Supabase.

Usage:
    python createdb.py            # use DATABASE_URL (pooler, port 6543)
    python createdb.py --direct   # use DIRECT_URL (port 5432, better for DDL)
    python createdb.py --check    # test the credentials, create nothing

The script is idempotent: every statement in models.SCHEMA_SQL uses
IF NOT EXISTS or is a plain ENABLE ROW LEVEL SECURITY, so it is safe to rerun.
"""

from __future__ import annotations

import argparse
import sys

import psycopg
from psycopg.rows import dict_row

import supabase_db
from models import SCHEMA_SQL

EXPECTED_TABLES = (
    "users",
    "groups",
    "group_members",
    "trips",
    "trip_preferences",
    "negotiations",
    "itineraries",
    "person_plans",
)


def create_tables(*, direct: bool = False) -> list[dict]:
    """Apply SCHEMA_SQL and return the tables that exist afterwards."""
    with supabase_db.connect(direct=direct, row_factory=dict_row) as conn:
        conn.execute(SCHEMA_SQL)
        return conn.execute(
            """SELECT c.relname AS table_name,
                      c.relrowsecurity AS rls_enabled
               FROM pg_class c
               JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = 'public' AND c.relkind = 'r'
               ORDER BY c.relname"""
        ).fetchall()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--direct", action="store_true",
                      help="use DIRECT_URL instead of the port 6543 pooler")
    mode.add_argument("--check", action="store_true",
                      help="only verify the connection, do not create anything")
    args = parser.parse_args(argv)

    try:
        info = supabase_db.target_info(direct=args.direct)
    except supabase_db.SupabaseConfigError as exc:
        print(f"Configuration error:\n{exc}", file=sys.stderr)
        return 1

    print(f"Target : {info['host']}:{info['port']}/{info['database']}", flush=True)
    print(f"User   : {info['user']}", flush=True)
    print(f"Mode   : {info['mode']}", flush=True)

    if args.check:
        try:
            status = supabase_db.check(direct=args.direct)
        except psycopg.Error as exc:
            print(f"\nConnection failed:\n{exc}", file=sys.stderr)
            return 1
        print(f"Server : PostgreSQL {status['server_version']}")
        print(f"Public tables: {status['public_tables']}")
        return 0

    try:
        tables = create_tables(direct=args.direct)
    except psycopg.errors.InsufficientPrivilege as exc:
        print(
            "The database user is not allowed to create tables.\n"
            "Use the postgres role (the default in the Supabase connection "
            f"string).\n\n{exc}",
            file=sys.stderr,
        )
        return 1
    except psycopg.Error as exc:
        print(f"Could not apply the schema:\n{exc}", file=sys.stderr)
        return 1

    print("\nTables:")
    for table in tables:
        rls = "RLS on" if table["rls_enabled"] else "RLS OFF"
        print(f"  - {table['table_name']:<18} {rls}")

    missing = [t for t in EXPECTED_TABLES if t not in {t["table_name"] for t in tables}]
    if missing:
        print(f"\nMissing tables: {', '.join(missing)}", file=sys.stderr)
        return 1

    print("\nSupabase schema is ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
