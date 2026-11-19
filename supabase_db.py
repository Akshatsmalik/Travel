"""Supabase configuration and PostgreSQL connection helpers.

The planner talks to Supabase through its Postgres endpoint with psycopg, so
all the SQL in ``dbquery.py`` keeps working unchanged. This module exists
because Supabase connection strings need a little cleanup before libpq will
accept them:

* ``?pgbouncer=true`` and ``?connection_limit=1`` are Prisma-only options.
  libpq rejects the whole URL with ``invalid URI query parameter``, so they
  are stripped here.
* TLS is mandatory on Supabase, so ``sslmode=require`` is added when missing.
* The pooler on port 6543 runs PgBouncer in transaction mode, which cannot
  keep named prepared statements alive between queries, so
  ``prepare_threshold`` is disabled for psycopg.

Environment variables (``.env``)::

    DATABASE_URL                pooler connection string (port 6543)
    DIRECT_URL                  session / direct string (port 5432)
    SUPABASE_URL                https://<project-ref>.supabase.co  (optional)
    SUPABASE_ANON_KEY           public key for the REST client     (optional)
    SUPABASE_SERVICE_ROLE_KEY   secret key, server side only       (optional)
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

load_dotenv()

#: Options that the Supabase dashboard puts in the URL for other clients.
_DROPPED_QUERY_PARAMS = {"pgbouncer", "connection_limit", "pool_timeout", "schema"}

#: Fragments that mean the user never replaced the template password.
_PLACEHOLDER_MARKERS = (
    "your-password",
    "your_password",
    "yourpassword",
    "[password]",
    "<password>",
    "changeme",
)

_SCHEME_RE = re.compile(r"^(postgres(?:ql)?)://", re.IGNORECASE)

_SSL_MODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}


class SupabaseConfigError(RuntimeError):
    """Raised when Supabase settings are missing, still placeholders, or invalid."""


@dataclass(frozen=True)
class SupabaseConfig:
    """Everything the app reads from ``.env`` for Supabase."""

    url: str | None
    anon_key: str | None
    service_role_key: str | None
    database_url: str | None
    direct_url: str | None

    @property
    def project_ref(self) -> str | None:
        """The project ref, taken from the pooler user (``postgres.<ref>``)."""
        for candidate in (self.database_url, self.direct_url, self.url):
            if not candidate:
                continue
            if candidate.startswith("http"):
                host = candidate.split("//", 1)[-1].split("/", 1)[0]
                if host.endswith(".supabase.co"):
                    return host.split(".", 1)[0]
                continue
            try:
                parsed = _parse(candidate)
            except SupabaseConfigError:
                continue
            if parsed["user"] and "." in parsed["user"]:
                return parsed["user"].split(".", 1)[1]
        return None


def load_config() -> SupabaseConfig:
    """Read the Supabase-related environment variables."""
    return SupabaseConfig(
        url=_env("SUPABASE_URL"),
        anon_key=_env("SUPABASE_ANON_KEY") or _env("SUPABASE_PUBLISHABLE_KEY"),
        service_role_key=_env("SUPABASE_SERVICE_ROLE_KEY"),
        database_url=_env("DATABASE_URL"),
        direct_url=_env("DIRECT_URL"),
    )


def _env(name: str) -> str | None:
    value = os.getenv(name)
    if value is None:
        return None
    value = value.strip().strip('"').strip("'")
    return value or None


# --------------------------------------------------------------------------
# Connection string handling
# --------------------------------------------------------------------------

def _parse(url: str, env_name: str = "DATABASE_URL") -> dict[str, Any]:
    """Split a Postgres URI without choking on brackets or Prisma options."""
    match = _SCHEME_RE.match(url.strip())
    if not match:
        raise SupabaseConfigError(
            f"{env_name} must start with postgresql:// (got {url[:24]!r})."
        )

    rest = url.strip()[match.end():]
    if "@" not in rest:
        raise SupabaseConfigError(
            f"{env_name} is missing the user:password@ part."
        )

    # Split at the last '@': host names never contain one, so passwords with a
    # raw '@' (common in generated Supabase passwords) still parse correctly.
    userinfo, hostpart = rest.rsplit("@", 1)
    hostpart, _, query = hostpart.partition("?")
    hostpart, _, database = hostpart.partition("/")

    if ":" in userinfo:
        user, _, password = userinfo.partition(":")
    else:
        user, password = userinfo, ""

    host, port = _split_host_port(hostpart, env_name)

    return {
        "scheme": match.group(1).lower(),
        "user": unquote(user),
        "password": unquote(password),
        "host": host,
        "port": port,
        "database": unquote(database) or "postgres",
        "query": parse_qsl(query, keep_blank_values=True),
    }


def _split_host_port(hostpart: str, env_name: str) -> tuple[str, int]:
    if not hostpart:
        raise SupabaseConfigError(f"{env_name} has no host name.")

    if hostpart.startswith("["):  # IPv6 literal
        end = hostpart.find("]")
        if end == -1:
            raise SupabaseConfigError(f"{env_name} has a malformed IPv6 host.")
        host = hostpart[: end + 1]
        remainder = hostpart[end + 1 :]
        port = remainder[1:] if remainder.startswith(":") else ""
    else:
        host, _, port = hostpart.partition(":")

    if not host:
        raise SupabaseConfigError(f"{env_name} has no host name.")
    try:
        return host, int(port) if port else 5432
    except ValueError:
        raise SupabaseConfigError(
            f"{env_name} has an invalid port: {port!r}."
        ) from None


def _looks_like_placeholder(password: str) -> bool:
    lowered = password.lower()
    if not lowered:
        return True
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


def database_url(*, direct: bool = False, config: SupabaseConfig | None = None) -> str:
    """Return a libpq-safe connection string.

    ``direct=True`` uses ``DIRECT_URL`` (session mode, port 5432), which is the
    better choice for DDL, migrations and anything that needs prepared
    statements or ``LISTEN``.
    """
    config = config or load_config()
    env_name = "DIRECT_URL" if direct else "DATABASE_URL"
    raw = config.direct_url if direct else config.database_url

    if not raw:
        raise SupabaseConfigError(
            f"{env_name} is missing. Copy the connection string from Supabase: "
            "Dashboard -> Project Settings -> Database -> Connection string -> URI."
        )

    parsed = _parse(raw, env_name)
    if _looks_like_placeholder(parsed["password"]):
        raise SupabaseConfigError(
            f"The password in {env_name} is empty or still the Supabase template "
            f"placeholder ({parsed['password'] or 'empty'}).\n"
            "Fix it in .env: replace [YOUR-PASSWORD] with your database password "
            "(Dashboard -> Project Settings -> Database -> Reset database password "
            "if you do not know it).\n"
            "If the password contains @ : / ? # % or a space, percent-encode it: "
            "supabase_db.quote_password('your password')."
        )

    query = [
        (key, value)
        for key, value in parsed["query"]
        if key.lower() not in _DROPPED_QUERY_PARAMS
    ]
    if not any(key.lower() == "sslmode" for key, _ in query):
        query.append(("sslmode", "require"))

    return (
        f"{parsed['scheme']}://{quote(parsed['user'], safe='')}"
        f":{quote(parsed['password'], safe='')}"
        f"@{parsed['host']}:{parsed['port']}"
        f"/{quote(parsed['database'], safe='')}?{urlencode(query)}"
    )


def quote_password(password: str) -> str:
    """Percent-encode a database password so it is safe inside a URL."""
    return quote(password, safe="")


def target_info(*, direct: bool = False) -> dict[str, Any]:
    """Human-friendly description of the endpoint we are about to use."""
    parsed = _parse(database_url(direct=direct))
    port = parsed["port"]
    if port == 6543:
        mode = "transaction pooler (PgBouncer)"
    elif port == 5432 and parsed["host"].endswith("pooler.supabase.com"):
        mode = "session pooler"
    else:
        mode = "direct connection"
    ref = parsed["user"].split(".", 1)[1] if "." in parsed["user"] else None
    return {
        "host": parsed["host"],
        "port": port,
        "database": parsed["database"],
        "user": parsed["user"],
        "mode": mode,
        "project_ref": ref,
    }


# --------------------------------------------------------------------------
# Connections
# --------------------------------------------------------------------------

def connect(
    *,
    direct: bool = False,
    row_factory: Any = None,
    **overrides: Any,
) -> psycopg.Connection:
    """Open a psycopg connection to Supabase with sane defaults.

    ``prepare_threshold=None`` disables named prepared statements, which the
    transaction pooler cannot keep between queries. ``autocommit`` is left off
    so ``with connect() as conn:`` still commits once at the end.
    """
    params: dict[str, Any] = {
        "sslmode": "require",
        "connect_timeout": 15,
        "prepare_threshold": None,
        "application_name": "group-travel-planner",
    }
    params.update(overrides)
    if row_factory is not None:
        params["row_factory"] = row_factory

    return psycopg.connect(database_url(direct=direct), **params)


def check(*, direct: bool = False) -> dict[str, Any]:
    """Run a couple of trivial queries to prove the credentials work."""
    with connect(direct=direct, row_factory=dict_row) as conn:
        row = conn.execute(
            "SELECT current_user AS user, current_database() AS database,"
            " current_setting('server_version') AS server_version,"
            " (SELECT count(*) FROM information_schema.tables"
            "  WHERE table_schema = 'public') AS public_tables"
        ).fetchone()
    return row or {}


# --------------------------------------------------------------------------
# Optional: Supabase REST / Auth / Storage client
# --------------------------------------------------------------------------

@lru_cache(maxsize=2)
def get_supabase_client(*, service_role: bool = False):
    """Return a ``supabase-py`` client for REST, Auth and Storage.

    The SQL path above does not need this. Install it only when you start using
    the HTTP API::

        pip install supabase

    Keep ``service_role=True`` on the server only; it bypasses row level
    security.
    """
    try:
        from supabase import create_client
    except ImportError:  # pragma: no cover - optional dependency
        raise RuntimeError(
            "supabase-py is not installed. Run: pip install supabase"
        ) from None

    config = load_config()
    if not config.url:
        raise SupabaseConfigError(
            "SUPABASE_URL is missing from .env "
            "(Dashboard -> Project Settings -> API -> Project URL)."
        )
    key = config.service_role_key if service_role else config.anon_key
    if not key:
        key_name = "SUPABASE_SERVICE_ROLE_KEY" if service_role else "SUPABASE_ANON_KEY"
        raise SupabaseConfigError(f"{key_name} is missing from .env.")
    return create_client(config.url, key)


if __name__ == "__main__":
    for label, use_direct in (("DATABASE_URL", False), ("DIRECT_URL", True)):
        try:
            info = target_info(direct=use_direct)
            print(f"{label}: {info['user']}@{info['host']}:{info['port']}"
                  f"/{info['database']} [{info['mode']}]")
        except SupabaseConfigError as exc:
            print(f"{label}: {exc}")
