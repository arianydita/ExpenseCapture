"""Runs supabase/migrations + tests/sql/workflow_test.sql on a scratch Postgres.

Set TEST_PG="-h /tmp -p 5433 -U postgres" (psql connection args) to enable. Skipped otherwise.
"""
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STUB = """
do $$ begin
  if not exists (select 1 from pg_roles where rolname='anon') then create role anon nologin; end if;
  if not exists (select 1 from pg_roles where rolname='authenticated') then create role authenticated nologin; end if;
  if not exists (select 1 from pg_roles where rolname='service_role') then create role service_role nologin bypassrls; end if;
end $$;
create schema auth; create table auth.users (id uuid primary key, email text);
create function auth.uid() returns uuid language sql stable as
  $f$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $f$;
create schema storage;
create table storage.buckets (id text primary key, name text, public boolean, file_size_limit bigint,
                              allowed_mime_types text[]);
grant usage on schema public, auth to anon, authenticated, service_role;
grant execute on function auth.uid() to anon, authenticated;
"""

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_PG") or not shutil.which("psql"),
                                reason="set TEST_PG to run database tests")


def psql(args: list[str], db: str, sql: str | None = None, file: Path | None = None) -> str:
    cmd = ["psql", *args, "-d", db, "-v", "ON_ERROR_STOP=1", "-q", "-t"]
    cmd += ["-f", str(file)] if file else ["-c", sql]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_migrations_and_workflow():
    args = os.environ["TEST_PG"].split()
    db = "ec_test_" + uuid.uuid4().hex[:8]
    psql(args, "postgres", f"create database {db}")
    try:
        psql(args, db, STUB)
        for f in sorted((ROOT / "supabase" / "migrations").glob("*.sql")):
            psql(args, db, file=f)
        out = psql(args, db, file=ROOT / "tests" / "sql" / "workflow_test.sql")
        assert "ALL DB TESTS PASSED" in out
    finally:
        psql(args, "postgres", f"drop database if exists {db}")
