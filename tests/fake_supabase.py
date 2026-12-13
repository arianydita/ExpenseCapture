"""A small stand-in for Supabase's REST layer (PostgREST + Storage) backed by a real Postgres.

User-scoped clients run each query as the `authenticated` role with the user's id, so RLS applies
exactly as in production. Supports the filter subset the API uses.
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import uuid

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from api.lib.db import DbError

STORAGE: dict[tuple[str, str], bytes] = {}


def _jsonable(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    return v


class FakeRest:
    def __init__(self, dsn: str, user_id: str | None = None):
        self.dsn, self.user_id = dsn, user_id
        self._types: dict[str, dict[str, str]] = {}

    # ----- helpers -----
    def _run(self, query, params=(), fetch=True):
        with psycopg.connect(self.dsn, autocommit=False) as conn:
            with conn.cursor() as cur:
                if self.user_id:
                    cur.execute("set local role authenticated")
                    cur.execute("select set_config('request.jwt.claim.sub', %s, true)", (self.user_id,))
                else:
                    # Same role the Supabase secret key maps to, so missing grants fail here too.
                    cur.execute("set local role service_role")
                try:
                    cur.execute(query, params)
                except psycopg.errors.InsufficientPrivilege as e:
                    conn.rollback()
                    raise DbError(403, str(e).split("\n")[0])
                except psycopg.Error as e:
                    conn.rollback()
                    raise DbError(400, (e.diag.message_primary or str(e)).split("\n")[0])
                rows = []
                if fetch and cur.description:
                    cols = [c.name for c in cur.description]
                    rows = [{k: _jsonable(v) for k, v in zip(cols, r)} for r in cur.fetchall()]
            conn.commit()
        return rows

    def _coltypes(self, table):
        if table not in self._types:
            with psycopg.connect(self.dsn) as conn:
                rows = conn.execute("select column_name, udt_name from information_schema.columns "
                                    "where table_schema='public' and table_name=%s", (table,)).fetchall()
            self._types[table] = dict(rows)
        return self._types[table]

    def _val(self, table, col, v):
        t = self._coltypes(table).get(col)
        if t == "jsonb" and v is not None:
            return Jsonb(v)
        if t == "_uuid" and v is not None:
            return [uuid.UUID(x) for x in v]
        return v

    def _where(self, params: dict):
        clauses, args = [], []
        for k, v in params.items():
            if k in ("select", "order", "limit", "on_conflict"):
                continue
            op, _, val = v.partition(".")
            col = sql.Identifier(k)
            if op == "eq":
                clauses.append(sql.SQL("{}::text = %s").format(col)); args.append(val)
            elif op == "gt":
                clauses.append(sql.SQL("{} > %s").format(col)); args.append(val)
            elif op == "in":
                items = [x for x in val.strip("()").split(",") if x]
                clauses.append(sql.SQL("{}::text = any(%s)").format(col)); args.append(items)
            elif v == "not.is.null":
                clauses.append(sql.SQL("{} is not null").format(col))
            elif v == "is.null":
                clauses.append(sql.SQL("{} is null").format(col))
            else:
                raise NotImplementedError(v)
        w = sql.SQL(" where ") + sql.SQL(" and ").join(clauses) if clauses else sql.SQL("")
        return w, args

    # ----- PostgREST surface -----
    def select(self, table, params):
        w, args = self._where(params)
        q = sql.SQL("select * from {}").format(sql.Identifier(table)) + w
        if params.get("order"):
            parts = []
            for o in params["order"].split(","):
                c, _, d = o.partition(".")
                parts.append(sql.SQL("{} {}").format(sql.Identifier(c), sql.SQL("desc" if d == "desc" else "asc")))
            q += sql.SQL(" order by ") + sql.SQL(", ").join(parts)
        if params.get("limit"):
            q += sql.SQL(" limit {}").format(sql.Literal(int(params["limit"])))
        return self._run(q, args)

    def one(self, table, params):
        rows = self.select(table, {**params, "limit": "1"})
        return rows[0] if rows else None

    def insert(self, table, rows):
        rows = rows if isinstance(rows, list) else [rows]
        out = []
        for r in rows:
            cols = list(r)
            q = sql.SQL("insert into {} ({}) values ({}) returning *").format(
                sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, cols)),
                sql.SQL(", ").join(sql.Placeholder() * len(cols)))
            out += self._run(q, [self._val(table, c, r[c]) for c in cols])
        return out

    def upsert(self, table, rows, on_conflict):
        rows = rows if isinstance(rows, list) else [rows]
        out = []
        keys = [k.strip() for k in on_conflict.split(",")]
        for r in rows:
            cols = list(r)
            upd = [c for c in cols if c not in keys]
            q = sql.SQL("insert into {} ({}) values ({}) on conflict ({}) do update set {} returning *").format(
                sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, cols)),
                sql.SQL(", ").join(sql.Placeholder() * len(cols)), sql.SQL(", ").join(map(sql.Identifier, keys)),
                sql.SQL(", ").join(sql.SQL("{} = excluded.{}").format(sql.Identifier(c), sql.Identifier(c))
                                   for c in upd))
            out += self._run(q, [self._val(table, c, r[c]) for c in cols])
        return out

    def update(self, table, match, values):
        w, args = self._where(match)
        cols = list(values)
        q = sql.SQL("update {} set {}").format(sql.Identifier(table), sql.SQL(", ").join(
            sql.SQL("{} = %s").format(sql.Identifier(c)) for c in cols)) + w + sql.SQL(" returning *")
        return self._run(q, [self._val(table, c, values[c]) for c in cols] + args)

    def delete(self, table, match):
        w, args = self._where(match)
        self._run(sql.SQL("delete from {}").format(sql.Identifier(table)) + w, args, fetch=False)

    def rpc(self, fn, args):
        names = list(args)
        q = sql.SQL("select to_jsonb(r) as j from {}({}) r").format(
            sql.Identifier(fn), sql.SQL(", ").join(sql.SQL("{} => %s").format(sql.Identifier(n)) for n in names))
        rows = self._run(q, [args[n] for n in names])
        j = rows[0]["j"] if rows else None
        if isinstance(j, dict) and list(j) == [fn]:
            return j[fn]
        return j

    # ----- Storage -----
    def signed_upload(self, bucket, path):
        return {"path": path, "url": f"https://fake/{bucket}/{path}?token=t"}

    def signed_url(self, bucket, path, expires_in=120):
        return f"https://fake/{bucket}/{path}?sig=1"

    def download(self, bucket, path, max_bytes):
        if (bucket, path) not in STORAGE:
            raise DbError(404, "file not found")
        data = STORAGE[(bucket, path)]
        if len(data) > max_bytes:
            raise DbError(413, "file too large")
        return data

    def remove(self, bucket, paths):
        for p in paths:
            STORAGE.pop((bucket, p), None)

    def upload(self, bucket, path, data, content_type):
        STORAGE[(bucket, path)] = data
