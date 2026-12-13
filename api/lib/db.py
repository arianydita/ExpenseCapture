"""Minimal Supabase REST client (PostgREST, GoTrue, Storage) over httpx.

- `user(token)` reads as the signed-in user, so Postgres RLS applies.
- `service()` writes with the service role. Only use after the API has checked
  the caller's role and ownership.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from .config import get_settings

TIMEOUT = httpx.Timeout(15.0)


class DbError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Rest:
    def __init__(self, base: str, apikey: str, bearer: str):
        self.base = base
        self.headers = {"apikey": apikey, "Authorization": f"Bearer {bearer}"}
        self.client = httpx.Client(timeout=TIMEOUT)

    def _check(self, r: httpx.Response) -> Any:
        if r.status_code >= 400:
            try:
                msg = r.json().get("message") or r.text
            except Exception:  # noqa: BLE001
                msg = r.text
            raise DbError(r.status_code, msg)
        return r.json() if r.content else None

    # PostgREST
    def select(self, table: str, params: dict[str, str]) -> list[dict]:
        return self._check(self.client.get(f"{self.base}/rest/v1/{table}", params=params, headers=self.headers))

    def one(self, table: str, params: dict[str, str]) -> dict | None:
        rows = self.select(table, {**params, "limit": "1"})
        return rows[0] if rows else None

    def insert(self, table: str, rows: list[dict] | dict) -> list[dict]:
        h = {**self.headers, "Prefer": "return=representation"}
        return self._check(self.client.post(f"{self.base}/rest/v1/{table}", json=rows, headers=h))

    def upsert(self, table: str, rows: list[dict] | dict, on_conflict: str) -> list[dict]:
        h = {**self.headers, "Prefer": "return=representation,resolution=merge-duplicates"}
        return self._check(self.client.post(f"{self.base}/rest/v1/{table}", params={"on_conflict": on_conflict},
                                            json=rows, headers=h))

    def update(self, table: str, match: dict[str, str], values: dict) -> list[dict]:
        h = {**self.headers, "Prefer": "return=representation"}
        return self._check(self.client.patch(f"{self.base}/rest/v1/{table}", params=match, json=values, headers=h))

    def delete(self, table: str, match: dict[str, str]) -> None:
        self._check(self.client.delete(f"{self.base}/rest/v1/{table}", params=match, headers=self.headers))

    def rpc(self, fn: str, args: dict) -> Any:
        return self._check(self.client.post(f"{self.base}/rest/v1/rpc/{fn}", json=args, headers=self.headers))

    # Storage
    def signed_upload(self, bucket: str, path: str) -> dict:
        r = self.client.post(f"{self.base}/storage/v1/object/upload/sign/{bucket}/{quote(path)}", headers=self.headers)
        data = self._check(r)
        return {"path": path, "url": f"{self.base}/storage/v1{data['url']}"}

    def signed_url(self, bucket: str, path: str, expires_in: int = 120) -> str:
        r = self.client.post(f"{self.base}/storage/v1/object/sign/{bucket}/{quote(path)}",
                             json={"expiresIn": expires_in}, headers=self.headers)
        data = self._check(r)
        return f"{self.base}/storage/v1{data['signedURL']}"

    def download(self, bucket: str, path: str, max_bytes: int) -> bytes:
        with self.client.stream("GET", f"{self.base}/storage/v1/object/{bucket}/{quote(path)}",
                                headers=self.headers) as r:
            if r.status_code >= 400:
                raise DbError(r.status_code, "file not found")
            buf = bytearray()
            for chunk in r.iter_bytes():
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise DbError(413, "file too large")
            return bytes(buf)

    def remove(self, bucket: str, paths: list[str]) -> None:
        """Delete stored objects (receipt images). Missing objects are ignored by Storage."""
        if paths:
            self._check(self.client.request("DELETE", f"{self.base}/storage/v1/object/{bucket}",
                                            json={"prefixes": paths}, headers=self.headers))

    def upload(self, bucket: str, path: str, data: bytes, content_type: str) -> None:
        h = {**self.headers, "Content-Type": content_type, "x-upsert": "false"}
        self._check(self.client.post(f"{self.base}/storage/v1/object/{bucket}/{quote(path)}", content=data, headers=h))


def service() -> Rest:
    s = get_settings()
    return Rest(s.supabase_url, s.supabase_service_key, s.supabase_service_key)


def user(token: str) -> Rest:
    s = get_settings()
    return Rest(s.supabase_url, s.supabase_anon_key, token)


def verify_token(token: str) -> dict:
    """Validate a Supabase access token with GoTrue. Returns {id, email}."""
    s = get_settings()
    r = httpx.get(f"{s.supabase_url}/auth/v1/user", timeout=TIMEOUT,
                  headers={"apikey": s.supabase_anon_key, "Authorization": f"Bearer {token}"})
    if r.status_code != 200:
        raise DbError(401, "invalid session")
    data = r.json()
    return {"id": data["id"], "email": data.get("email")}
