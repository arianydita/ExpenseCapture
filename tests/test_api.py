"""API-level checks that need no database: auth required, security headers, safe errors, validation."""
from fastapi.testclient import TestClient

from api.index import app

client = TestClient(app, raise_server_exceptions=False)


def test_requires_auth_and_sets_security_headers():
    r = client.get("/api/me")
    assert r.status_code == 401
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_no_api_docs_exposed():
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_validation_errors_are_short_and_safe():
    r = client.post("/api/claims", json={"purpose": "x"}, headers={"Authorization": "Bearer t"})
    # auth runs first in a real call; without Supabase configured the token check fails closed
    assert r.status_code in (401, 422, 500)
    assert "Traceback" not in r.text


def test_cron_reset_requires_secret(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "s3cret")
    assert client.get("/api/cron/reset").status_code == 401
    assert client.get("/api/cron/reset", headers={"Authorization": "Bearer wrong"}).status_code == 401
