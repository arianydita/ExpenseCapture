"""ExpenseCapture API (FastAPI on Vercel Python runtime). See PRD §11.

Authorisation model: every request carries the user's Supabase access token. Reads that the user
could do themselves go through a user-scoped client (RLS applies). Writes use the service role
only after this code has checked role and ownership. Workflow transitions (submit, approve, policy
activation) run inside Postgres functions so the rules hold atomically.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

try:
    from .lib import db as dbm
    from .lib.checks import find_duplicates
    from .lib.config import get_settings
    from .lib.export import to_csv, to_pdf
    from .lib.extract import build_prompt, extract_receipt
    from .lib.fx import Fx, FxUnavailable
    from .lib.llm_provider import LLMUnavailable, MockLLM, get_llm
    from .lib.places import PLACES, countries_for
    from .lib.policy_converter import convert_document, parse_document
    from .lib.policy_engine import evaluate
    from .lib.postprocess import calibrate, date_outside_trip, receipt_flags, validate_field_value
    from .lib.qa import answer, parse_question
    from .lib.rule_types import validate_params
    from .lib import schemas as S
    from .lib.security import SECURITY_HEADERS, check_file, clean_text, is_uuid, perceptual_hash, sha256
except ImportError:  # Vercel runs api/index.py as a top-level module
    from lib import db as dbm  # type: ignore
    from lib.checks import find_duplicates  # type: ignore
    from lib.config import get_settings  # type: ignore
    from lib.export import to_csv, to_pdf  # type: ignore
    from lib.extract import build_prompt, extract_receipt  # type: ignore
    from lib.fx import Fx, FxUnavailable  # type: ignore
    from lib.llm_provider import LLMUnavailable, MockLLM, get_llm  # type: ignore
    from lib.places import PLACES, countries_for  # type: ignore
    from lib.policy_converter import convert_document, parse_document  # type: ignore
    from lib.policy_engine import evaluate  # type: ignore
    from lib.postprocess import calibrate, date_outside_trip, receipt_flags, validate_field_value  # type: ignore
    from lib.qa import answer, parse_question  # type: ignore
    from lib.rule_types import validate_params  # type: ignore
    from lib import schemas as S  # type: ignore
    from lib.security import SECURITY_HEADERS, check_file, clean_text, is_uuid, perceptual_hash, sha256  # type: ignore

log = logging.getLogger("expensecapture")
app = FastAPI(title="ExpenseCapture API", docs_url=None, redoc_url=None, openapi_url=None)

LIMITS = {"process": (30, 600), "ask": (20, 600), "sign": (40, 600), "convert": (5, 3600), "write": (120, 600)}


# ---------------- infrastructure ----------------
@app.middleware("http")
async def headers_mw(request: Request, call_next):
    resp = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    return resp


@app.exception_handler(dbm.DbError)
async def db_error(_: Request, e: dbm.DbError):
    # Postgres raise exception messages from workflow functions are user-safe; others are not.
    safe = e.status in (400, 401, 403, 404, 409) and len(str(e)) < 200
    return JSONResponse({"error": str(e) if safe else "Request failed"}, status_code=e.status if safe else 500)


@app.exception_handler(HTTPException)
async def http_error(_: Request, e: HTTPException):
    return JSONResponse({"error": str(e.detail)}, status_code=e.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, e: RequestValidationError):
    first = e.errors()[0] if e.errors() else {}
    return JSONResponse({"error": f"Invalid input: {'.'.join(str(x) for x in first.get('loc', [])[1:])} "
                                  f"{first.get('msg', '')}".strip()}, status_code=422)


@app.exception_handler(Exception)
async def unhandled(_: Request, e: Exception):
    ref = uuid.uuid4().hex[:8]
    log.error("unhandled error ref=%s type=%s", ref, type(e).__name__)  # no PII, no stack in response
    return JSONResponse({"error": f"Something went wrong (ref {ref})"}, status_code=500)


class Ctx:
    def __init__(self, token: str, uid: str, profile: dict):
        self.token, self.uid, self.profile = token, uid, profile
        self.role = profile["role"]
        self.svc = dbm.service()
        self.usr = dbm.user(token)


def ctx(authorization: Annotated[str | None, Header()] = None) -> Ctx:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Sign in required")
    token = authorization[7:]
    try:
        u = dbm.verify_token(token)
    except dbm.DbError:
        raise HTTPException(401, "Session expired. Sign in again.")
    profile = dbm.service().one("profiles", {"id": f"eq.{u['id']}", "select": "*"})
    if not profile:
        raise HTTPException(403, "No profile for this account")
    return Ctx(token, u["id"], profile)


def limit(c: Ctx, bucket: str) -> None:
    n, window = LIMITS[bucket]
    if not c.svc.rpc("hit_rate_limit", {"p_bucket": f"{bucket}:{c.uid}", "p_limit": n,
                                        "p_window_seconds": window}):
        raise HTTPException(429, "Too many requests. Please wait a moment and try again.")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def need_uuid(*vals: str) -> None:
    if not all(is_uuid(v) for v in vals):
        raise HTTPException(404, "Not found")


def audit(c: Ctx, action: str, entity: str, entity_id: str | None, before=None, after=None) -> None:
    c.svc.insert("audit_log", {"actor_id": c.uid, "action": action, "entity": entity, "entity_id": entity_id,
                               "before": before, "after": after})


def get_claim(c: Ctx, claim_id: str, owner: bool = False, draft: bool = False) -> dict:
    need_uuid(claim_id)
    claim = c.usr.one("claims", {"id": f"eq.{claim_id}", "select": "*"})  # RLS decides visibility
    if not claim:
        raise HTTPException(404, "Claim not found")
    if owner and claim["owner_id"] != c.uid:
        raise HTTPException(403, "Only the claim owner can do this")
    if draft and claim["status"] != "draft":
        raise HTTPException(409, "Only draft claims can be changed")
    return claim


def make_fx(svc: dbm.Rest) -> Fx:
    s = get_settings()

    def cache_get(on, base, quote):
        row = svc.one("fx_rates", {"requested_date": f"eq.{on}", "base": f"eq.{base}", "quote": f"eq.{quote}",
                                   "select": "rate,rate_date"})
        return (Decimal(str(row["rate"])), row["rate_date"]) if row else None

    def cache_put(on, base, quote, rate, rate_date):
        svc.upsert("fx_rates", {"requested_date": on, "base": base, "quote": quote, "rate": str(rate),
                                "rate_date": rate_date}, "requested_date,base,quote")

    return Fx(s.fx_base_url, cache_get, cache_put)


def active_policy(svc: dbm.Rest) -> tuple[dict | None, list[dict]]:
    v = svc.one("policy_versions", {"status": "eq.active", "select": "*"})
    rules = svc.select("policy_rules", {"policy_version_id": f"eq.{v['id']}", "active": "eq.true",
                                        "select": "*"}) if v else []
    return v, rules


def load_receipts(svc: dbm.Rest, claim_id: str) -> list[dict]:
    recs = svc.select("receipts", {"claim_id": f"eq.{claim_id}", "select": "*", "order": "created_at.asc"})
    if not recs:
        return []
    ids = "(" + ",".join(r["id"] for r in recs) + ")"
    fields = svc.select("receipt_fields", {"receipt_id": f"in.{ids}", "select": "*"})
    items = svc.select("line_items", {"receipt_id": f"in.{ids}", "select": "*"})
    convs = svc.select("receipt_conversions", {"receipt_id": f"in.{ids}", "select": "*"})
    splits = svc.select("split_shares", {"receipt_id": f"in.{ids}", "select": "*"})
    for r in recs:
        r["field_rows"] = {f["field"]: f for f in fields if f["receipt_id"] == r["id"]}
        r["fields"] = {k: v["value"] for k, v in r["field_rows"].items()}
        r["line_items"] = [i for i in items if i["receipt_id"] == r["id"]]
        r["conversions"] = {x["target"]: x for x in convs if x["receipt_id"] == r["id"]}
        r["splits"] = [x for x in splits if x["receipt_id"] == r["id"]]
    return recs


# ---------------- pipeline ----------------
def convert_receipt(svc: dbm.Rest, fx: Fx, claim: dict, rec: dict) -> bool:
    """(Re)compute conversions for the report currency and IDR. Returns False if a rate is unavailable."""
    svc.delete("receipt_conversions", {"receipt_id": f"eq.{rec['id']}"})
    f = rec["fields"]
    if not (f.get("date") and f.get("total") and f.get("currency")):
        return True  # missing fields are flagged separately
    rows = []
    try:
        for target in sorted({claim["report_currency"], "IDR"}):
            c = fx.convert(Decimal(f["total"]), f["date"], f["currency"], target)
            rows.append({"receipt_id": rec["id"], "target": target, "rate": str(c["rate"]),
                         "rate_date": c["rate_date"], "source": c["source"],
                         "converted_amount": str(c["converted_amount"])})
    except FxUnavailable as e:
        log.warning("fx unavailable for receipt %s: %s", rec["id"], e)
        svc.update("receipts", {"id": f"eq.{rec['id']}"}, {"error": f"fx: {e}"[:300]})
        return False
    svc.insert("receipt_conversions", rows)
    if (rec.get("error") or "").startswith("fx:"):
        svc.update("receipts", {"id": f"eq.{rec['id']}"}, {"error": None})
    return True


def recompute_flags(svc: dbm.Rest, claim: dict, fx: Fx | None = None) -> list[dict]:
    fx = fx or make_fx(svc)
    recs = load_receipts(svc, claim["id"])
    owner = svc.one("profiles", {"id": f"eq.{claim['owner_id']}", "select": "grade"})
    version, rules = active_policy(svc)
    new: list[dict] = []
    for r in recs:
        if r["status"] == "failed":
            new.append({"type": "unreadable", "receipt_id": r["id"], "field": None, "severity": "blocker",
                        "message": "Processing failed. Retry, or remove this receipt."})
            continue
        if r["status"] != "done" and r["status"] != "checking":
            continue
        rows = {k: {"value": v["value"], "level": v["level"], "confirmed": v["confirmed"]}
                for k, v in r["field_rows"].items()}
        for fl in receipt_flags(rows, r.get("quality") or {}, [i["amount"] for i in r["line_items"]]):
            new.append({**fl, "receipt_id": r["id"]})
        f = r["fields"]
        if f.get("date") and f.get("total") and f.get("currency") and not r["conversions"]:
            err = r.get("error") or ""
            why = err[3:].strip() if err.startswith("fx:") else ""
            new.append({"type": "fx_unavailable", "receipt_id": r["id"], "field": "total", "severity": "blocker",
                        "message": f"Exchange rate unavailable for {f['currency']} on {f['date']}"
                                   f"{' (' + why + ')' if why else ''}. Retry conversion before submitting (§9.6)."})
        out = date_outside_trip(f.get("date"), date.fromisoformat(str(claim["trip_start"])),
                                date.fromisoformat(str(claim["trip_end"])))
        if out:
            new.append({**out, "receipt_id": r["id"]})
    dups = find_duplicates([{"id": r["id"], "sha256": r.get("sha256"), "phash": r.get("perceptual_hash"),
                             "merchant": r["fields"].get("merchant"), "date": r["fields"].get("date"),
                             "total": r["fields"].get("total")} for r in recs])
    for rid, others in dups.items():
        new.append({"type": "duplicate", "receipt_id": rid, "field": None, "severity": "blocker",
                    "message": f"Looks like a duplicate of {len(others)} other receipt(s) (§3.6). Remove one, "
                               "or mark as checked if they are different expenses."})
    if rules:
        def conv(amount, on, frm, to):
            return fx.convert(Decimal(str(amount)), on, frm, to)["converted_amount"]

        facts = [{"id": r["id"], "category": r["fields"].get("category"), "date": r["fields"].get("date"),
                  "total": Decimal(r["fields"]["total"]) if r["fields"].get("total") else None,
                  "currency": r["fields"].get("currency"), "merchant": r["fields"].get("merchant"),
                  "pax_n": len(r.get("pax_ids") or []) or max(1, int(claim.get("pax_count") or 1)),
                  "texts": [t for i in r["line_items"] for t in (i.get("description_en"), i.get("description_original")) if t]}
                 for r in recs if r["status"] == "done"]
        for fl in evaluate(claim, owner["grade"] if owner else "C", facts, rules, conv):
            new.append({**fl, "policy_version_id": version["id"]})

    old = svc.select("flags", {"claim_id": f"eq.{claim['id']}", "select": "*"})
    key = lambda f: (f["type"], f.get("receipt_id"), f.get("field"), f.get("rule_id"))  # noqa: E731
    resolved = {key(o): o for o in old if o["resolved"]}
    rows = []
    for n in new:
        o = resolved.get(key(n))
        rows.append({"claim_id": claim["id"], "receipt_id": n.get("receipt_id"), "type": n["type"],
                     "field": n.get("field"), "message": n["message"], "severity": n["severity"],
                     "rule_id": n.get("rule_id"), "policy_version_id": n.get("policy_version_id"),
                     "clause_ref": n.get("clause_ref"), "resolved": bool(o),
                     "resolved_by": o["resolved_by"] if o else None})
    svc.delete("flags", {"claim_id": f"eq.{claim['id']}"})
    return svc.insert("flags", rows) if rows else []


def _llm():
    try:
        return get_llm()
    except LLMUnavailable:
        return MockLLM()


# ---------------- routes: profile & claims ----------------
@app.get("/api/me")
def me(c: Ctx = Depends(ctx)):
    return {"profile": c.profile, "places": PLACES}


@app.post("/api/claims")
def create_claim(body: S.ClaimCreate, c: Ctx = Depends(ctx)):
    limit(c, "write")
    if body.trip_end < body.trip_start:
        raise HTTPException(422, "Trip end must be on or after trip start")
    if body.trip_start > date.today():
        raise HTTPException(422, "Claims are for trips that have started")
    try:
        countries = countries_for(body.destinations)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if body.pax_count > 1 and len(body.pax) != body.pax_count:
        raise HTTPException(422, f"Enter the name and department of all {body.pax_count} pax (§3.9)")
    claim = c.svc.insert("claims", {
        "owner_id": c.uid, "purpose": clean_text(body.purpose, 500), "trip_start": body.trip_start.isoformat(),
        "trip_end": body.trip_end.isoformat(), "destinations": body.destinations, "countries": countries,
        "report_currency": body.report_currency, "pax_count": body.pax_count})[0]
    if body.pax:
        c.svc.insert("claim_pax", [{"claim_id": claim["id"], "name": clean_text(p.name, 120),
                                    "department": clean_text(p.department, 120), "is_claimant": p.is_claimant}
                                   for p in body.pax])
    audit(c, "claim.create", "claims", claim["id"], after=claim)
    return claim


@app.get("/api/claims/{claim_id}")
def claim_detail(claim_id: str, c: Ctx = Depends(ctx)):
    claim = get_claim(c, claim_id)
    recs = load_receipts(c.svc, claim_id)
    flags = c.svc.select("flags", {"claim_id": f"eq.{claim_id}", "select": "*", "order": "created_at.asc"})
    pax = c.svc.select("claim_pax", {"claim_id": f"eq.{claim_id}", "select": "*"})
    approvals = c.svc.select("approvals", {"claim_id": f"eq.{claim_id}", "select": "*", "order": "decided_at.asc"})
    owner = c.svc.one("profiles", {"id": f"eq.{claim['owner_id']}", "select": "id,name,department,grade,manager_id"})
    version = (c.svc.one("policy_versions", {"id": f"eq.{claim['policy_version_id']}", "select": "version_no"})
               if claim.get("policy_version_id") else None)
    for r in recs:
        r.pop("extraction_raw", None)
    return {"claim": claim, "receipts": recs, "flags": flags, "pax": pax, "approvals": approvals,
            "owner": owner, "policy_version_no": version["version_no"] if version else None,
            "can_decide": _can_decide(c, claim, owner)}


def _can_decide(c: Ctx, claim: dict, owner: dict | None) -> bool:
    if claim["owner_id"] == c.uid:
        return False
    st = claim["status"]
    return ((st == "submitted" and owner and owner.get("manager_id") == c.uid)
            or (st == "manager_approved" and c.role == "division_head")
            or (st == "dh_approved" and c.role == "finance_officer"))


@app.post("/api/claims/{claim_id}/chat")
def add_chat(claim_id: str, body: S.ChatIn, c: Ctx = Depends(ctx)):
    get_claim(c, claim_id, owner=True)
    return c.svc.insert("chat_messages", {"claim_id": claim_id, "role": body.role,
                                          "content": clean_text(body.content, 4000)})[0]


# ---------------- receipts ----------------
@app.post("/api/uploads/sign")
def sign_upload(body: S.UploadSignIn, c: Ctx = Depends(ctx)):
    limit(c, "sign")
    claim = get_claim(c, body.claim_id, owner=True, draft=True)
    count = len(c.svc.select("receipts", {"claim_id": f"eq.{claim['id']}", "select": "id"}))
    if count >= 10:
        raise HTTPException(409, "This claim already has 10 receipts (§3.8). Start a follow-up claim.")
    path = f"{c.uid}/{claim['id']}/{uuid.uuid4().hex}.{body.file_type}"
    try:
        rec = c.svc.insert("receipts", {"claim_id": claim["id"], "file_path": path, "file_type": body.file_type,
                                        "file_size_bytes": body.file_size})[0]
    except dbm.DbError:
        raise HTTPException(409, "This claim already has 10 receipts (§3.8).")
    signed = c.svc.signed_upload("receipts", path)
    return {"receipt_id": rec["id"], "path": path, "upload_url": signed["url"]}


@app.post("/api/receipts/{receipt_id}/process")
def process_receipt(receipt_id: str, c: Ctx = Depends(ctx)):
    limit(c, "process")
    need_uuid(receipt_id)
    rec = c.svc.one("receipts", {"id": f"eq.{receipt_id}", "select": "*"})
    if not rec:
        raise HTTPException(404, "Receipt not found")
    claim = get_claim(c, rec["claim_id"], owner=True, draft=True)
    svc, s = c.svc, get_settings()
    svc.update("receipts", {"id": f"eq.{receipt_id}"}, {"status": "extracting", "error": None})
    try:
        data = svc.download("receipts", rec["file_path"], 1_048_576)
        check_file(data, rec["file_type"])
    except (ValueError, dbm.DbError) as e:
        msg = str(e) if isinstance(e, ValueError) else "Upload not found. Upload the file again."
        svc.update("receipts", {"id": f"eq.{receipt_id}"}, {"status": "failed", "error": msg})
        recompute_flags(svc, claim)
        raise HTTPException(422, msg)
    llm = _llm()
    labels = [PLACES[d]["label"] for d in claim["destinations"] if d in PLACES]
    ex, raw = extract_receipt(llm, data, rec["file_type"],
                              build_prompt(labels, claim["trip_start"], claim["trip_end"]))
    fields = calibrate(ex, date.fromisoformat(claim["trip_start"]), date.fromisoformat(claim["trip_end"]),
                       claim["countries"])
    svc.delete("receipt_fields", {"receipt_id": f"eq.{receipt_id}"})
    svc.delete("line_items", {"receipt_id": f"eq.{receipt_id}"})
    svc.insert("receipt_fields", [{"receipt_id": receipt_id, "field": k,
                                   **{x: clean_text(v[x], 300) if isinstance(v[x], str) else v[x]
                                      for x in ("ai_value", "value", "confidence", "level", "source_text",
                                                "reason", "confirmed")}} for k, v in fields.items()])
    if ex.line_items:
        svc.insert("line_items", [{"receipt_id": receipt_id, "description_en": clean_text(li.description_en, 300),
                                   "description_original": clean_text(li.description_original, 300),
                                   "amount": li.amount, "confidence": round(li.confidence, 2)}
                                  for li in ex.line_items[:60]])
    svc.update("receipts", {"id": f"eq.{receipt_id}"}, {
        "status": "converting", "sha256": sha256(data), "perceptual_hash": perceptual_hash(data, rec["file_type"]),
        "language": clean_text(ex.language, 10), "quality": ex.quality.model_dump(), "extraction_raw": raw,
        "model": getattr(llm, "name", "mock"), "prompt_version": s.prompt_version})
    fx = make_fx(svc)
    rec = load_receipts(svc, claim["id"])
    this = next(r for r in rec if r["id"] == receipt_id)
    convert_receipt(svc, fx, claim, this)
    svc.update("receipts", {"id": f"eq.{receipt_id}"}, {"status": "done"})
    recompute_flags(svc, claim, fx)
    return claim_detail(claim["id"], c)


@app.get("/api/receipts/{receipt_id}/file")
def receipt_file(receipt_id: str, c: Ctx = Depends(ctx)):
    """Short-lived signed link to view the receipt (owner, approvers and finance only, via RLS)."""
    need_uuid(receipt_id)
    rec = c.usr.one("receipts", {"id": f"eq.{receipt_id}", "select": "id,file_path,file_type"})
    if not rec:
        raise HTTPException(404, "Receipt not found")
    if rec["file_path"].rsplit("/", 1)[-1].startswith("demo-"):
        return {"url": None, "file_type": rec["file_type"], "note": "Seeded demo receipt has no image"}
    return {"url": c.svc.signed_url("receipts", rec["file_path"], 120), "file_type": rec["file_type"]}


@app.patch("/api/receipts/{receipt_id}/fields")
def edit_field(receipt_id: str, body: S.FieldEdit, c: Ctx = Depends(ctx)):
    limit(c, "write")
    need_uuid(receipt_id)
    rec = c.svc.one("receipts", {"id": f"eq.{receipt_id}", "select": "id,claim_id"})
    if not rec:
        raise HTTPException(404, "Receipt not found")
    claim = get_claim(c, rec["claim_id"], owner=True, draft=True)
    row = c.svc.one("receipt_fields", {"receipt_id": f"eq.{receipt_id}", "field": f"eq.{body.field}", "select": "*"})
    if not row:
        raise HTTPException(409, "Receipt has not been processed yet")
    if body.confirm_only:
        if row["value"] in (None, "") and body.field not in S.OPTIONAL_AMOUNTS:
            raise HTTPException(422, "Enter a value before confirming")
        values = {"confirmed": True, "edited_by": c.uid, "edited_at": _now()}
    else:
        try:
            v = validate_field_value(body.field, body.value)
        except ValueError as e:
            raise HTTPException(422, str(e))
        values = {"value": v, "confirmed": True, "edited_by": c.uid, "edited_at": _now()}
    c.svc.update("receipt_fields", {"id": f"eq.{row['id']}"}, values)
    audit(c, "receipt_field.edit", "receipt_fields", row["id"], before={"value": row["value"]}, after=values)
    if body.field in ("date", "total", "currency"):
        fx = make_fx(c.svc)
        this = next(r for r in load_receipts(c.svc, claim["id"]) if r["id"] == receipt_id)
        convert_receipt(c.svc, fx, claim, this)
        recompute_flags(c.svc, claim, fx)
    else:
        recompute_flags(c.svc, claim)
    return claim_detail(claim["id"], c)


@app.post("/api/receipts/{receipt_id}/revert")
def revert_field(receipt_id: str, field: str, c: Ctx = Depends(ctx)):
    need_uuid(receipt_id)
    if field not in S.FIELDS:
        raise HTTPException(422, "Unknown field")
    rec = c.svc.one("receipts", {"id": f"eq.{receipt_id}", "select": "id,claim_id"})
    if not rec:
        raise HTTPException(404, "Receipt not found")
    claim = get_claim(c, rec["claim_id"], owner=True, draft=True)
    row = c.svc.one("receipt_fields", {"receipt_id": f"eq.{receipt_id}", "field": f"eq.{field}", "select": "*"})
    if not row:
        raise HTTPException(404, "Field not found")
    c.svc.update("receipt_fields", {"id": f"eq.{row['id']}"}, {"value": row["ai_value"], "confirmed": False})
    audit(c, "receipt_field.revert", "receipt_fields", row["id"], before={"value": row["value"]})
    fx = make_fx(c.svc)
    this = next(r for r in load_receipts(c.svc, claim["id"]) if r["id"] == receipt_id)
    convert_receipt(c.svc, fx, claim, this)
    recompute_flags(c.svc, claim, fx)
    return claim_detail(claim["id"], c)


@app.post("/api/receipts/{receipt_id}/retry-fx")
def retry_fx(receipt_id: str, c: Ctx = Depends(ctx)):
    need_uuid(receipt_id)
    rec = c.svc.one("receipts", {"id": f"eq.{receipt_id}", "select": "id,claim_id"})
    if not rec:
        raise HTTPException(404, "Receipt not found")
    claim = get_claim(c, rec["claim_id"], owner=True, draft=True)
    fx = make_fx(c.svc)
    this = next(r for r in load_receipts(c.svc, claim["id"]) if r["id"] == receipt_id)
    convert_receipt(c.svc, fx, claim, this)
    recompute_flags(c.svc, claim, fx)
    return claim_detail(claim["id"], c)


@app.delete("/api/receipts/{receipt_id}")
def delete_receipt(receipt_id: str, c: Ctx = Depends(ctx)):
    need_uuid(receipt_id)
    rec = c.svc.one("receipts", {"id": f"eq.{receipt_id}", "select": "*"})
    if not rec:
        raise HTTPException(404, "Receipt not found")
    claim = get_claim(c, rec["claim_id"], owner=True, draft=True)
    c.svc.delete("receipts", {"id": f"eq.{receipt_id}"})
    _remove_files(c, [rec["file_path"]])
    audit(c, "receipt.delete", "receipts", receipt_id, before={"file_path": rec["file_path"]})
    recompute_flags(c.svc, claim)
    return claim_detail(claim["id"], c)


@app.put("/api/receipts/{receipt_id}/splits")
def set_splits(receipt_id: str, body: S.SplitsIn, c: Ctx = Depends(ctx)):
    need_uuid(receipt_id)
    rec = c.svc.one("receipts", {"id": f"eq.{receipt_id}", "select": "id,claim_id"})
    if not rec:
        raise HTTPException(404, "Receipt not found")
    claim = get_claim(c, rec["claim_id"], owner=True, draft=True)
    pax_ids = {p["id"] for p in c.svc.select("claim_pax", {"claim_id": f"eq.{claim['id']}", "select": "id"})}
    rec_full = c.svc.one("receipts", {"id": f"eq.{receipt_id}", "select": "pax_ids"})
    if rec_full and rec_full.get("pax_ids"):
        pax_ids &= set(rec_full["pax_ids"])
    if any(s.pax_id not in pax_ids for s in body.splits):
        raise HTTPException(422, "Splits must reference pax on this receipt")
    if any((s.percent is None) == (s.amount is None) for s in body.splits):
        raise HTTPException(422, "Each split needs either a percent or an amount")
    if body.splits and all(s.percent is not None for s in body.splits):
        if abs(sum(Decimal(str(s.percent)) for s in body.splits) - 100) > Decimal("0.01"):
            raise HTTPException(422, "Percent splits must total 100")
    c.svc.delete("split_shares", {"receipt_id": f"eq.{receipt_id}"})
    if body.splits:
        c.svc.insert("split_shares", [{"receipt_id": receipt_id, "pax_id": s.pax_id, "percent": s.percent,
                                       "amount": s.amount} for s in body.splits])
    return claim_detail(claim["id"], c)


@app.post("/api/flags/{flag_id}/resolve")
def resolve_flag(flag_id: str, body: S.FlagResolve, c: Ctx = Depends(ctx)):
    need_uuid(flag_id)
    flag = c.svc.one("flags", {"id": f"eq.{flag_id}", "select": "*"})
    if not flag:
        raise HTTPException(404, "Flag not found")
    get_claim(c, flag["claim_id"], owner=True, draft=True)
    if flag["type"] in ("missing_field", "fx_unavailable", "low_confidence"):
        raise HTTPException(422, "Fix this by entering or confirming the value, not by dismissing it")
    if flag["type"] == "date_outside_trip":
        raise HTTPException(422, "Receipts must be dated within the trip. Correct the date, change the trip dates, "
                                 "or remove the receipt.")
    c.svc.update("flags", {"id": f"eq.{flag_id}"}, {"resolved": True, "resolved_by": c.uid})
    audit(c, "flag.resolve", "flags", flag_id, after={"note": clean_text(body.note, 300)})
    return {"ok": True}


@app.patch("/api/claims/{claim_id}")
def update_claim(claim_id: str, body: S.ClaimUpdate, c: Ctx = Depends(ctx)):
    """Edit trip details and pax while the claim is a draft."""
    limit(c, "write")
    claim = get_claim(c, claim_id, owner=True, draft=True)
    if body.trip_end < body.trip_start:
        raise HTTPException(422, "Trip end must be on or after trip start")
    if body.trip_start > date.today():
        raise HTTPException(422, "Claims are for trips that have started")
    try:
        countries = countries_for(body.destinations)
    except ValueError as e:
        raise HTTPException(422, str(e))
    existing = {p["id"]: p for p in c.svc.select("claim_pax", {"claim_id": f"eq.{claim_id}", "select": "*"})}
    if any(p.id and p.id not in existing for p in body.pax):
        raise HTTPException(422, "Unknown pax on this claim")
    keep_rows = body.pax if len(body.pax) > 1 else []  # a single traveller needs no pax list (§3.9)
    keep_ids = {p.id for p in keep_rows if p.id}
    for pid in set(existing) - keep_ids:
        c.svc.delete("claim_pax", {"id": f"eq.{pid}"})  # their split shares cascade
    for p in keep_rows:
        row = {"name": clean_text(p.name, 120), "department": clean_text(p.department, 120),
               "is_claimant": p.is_claimant}
        if p.id:
            c.svc.update("claim_pax", {"id": f"eq.{p.id}"}, row)
        else:
            c.svc.insert("claim_pax", {**row, "claim_id": claim_id})
    for r in c.svc.select("receipts", {"claim_id": f"eq.{claim_id}", "select": "id,pax_ids"}):
        if r.get("pax_ids"):
            left = [i for i in r["pax_ids"] if i in keep_ids]
            c.svc.update("receipts", {"id": f"eq.{r['id']}"}, {"pax_ids": left or None})
    values = {"purpose": clean_text(body.purpose, 500), "trip_start": body.trip_start.isoformat(),
              "trip_end": body.trip_end.isoformat(), "destinations": body.destinations, "countries": countries,
              "report_currency": body.report_currency, "pax_count": max(1, len(keep_rows))}
    updated = c.svc.update("claims", {"id": f"eq.{claim_id}"}, values)[0]
    audit(c, "claim.update", "claims", claim_id, before={k: claim.get(k) for k in values}, after=values)
    fx = make_fx(c.svc)
    if claim["report_currency"] != body.report_currency:
        for r in load_receipts(c.svc, claim_id):
            convert_receipt(c.svc, fx, updated, r)
    recompute_flags(c.svc, updated, fx)
    return claim_detail(claim_id, c)


@app.put("/api/receipts/{receipt_id}/pax")
def set_receipt_pax(receipt_id: str, body: S.ReceiptPaxIn, c: Ctx = Depends(ctx)):
    """Which of the claim's pax this receipt covers (e.g. a dinner for 2 of the 4 travellers)."""
    limit(c, "write")
    need_uuid(receipt_id)
    rec = c.svc.one("receipts", {"id": f"eq.{receipt_id}", "select": "id,claim_id"})
    if not rec:
        raise HTTPException(404, "Receipt not found")
    claim = get_claim(c, rec["claim_id"], owner=True, draft=True)
    all_ids = [p["id"] for p in c.svc.select("claim_pax", {"claim_id": f"eq.{claim['id']}", "select": "id"})]
    wanted = list(dict.fromkeys(body.pax_ids))
    if not all_ids:
        raise HTTPException(422, "Add pax to the claim first (Edit details)")
    if any(i not in all_ids for i in wanted):
        raise HTTPException(422, "Pax must be on this claim")
    c.svc.update("receipts", {"id": f"eq.{receipt_id}"},
                 {"pax_ids": None if set(wanted) == set(all_ids) else wanted})
    for sh in c.svc.select("split_shares", {"receipt_id": f"eq.{receipt_id}", "select": "id,pax_id"}):
        if sh["pax_id"] not in wanted:
            c.svc.delete("split_shares", {"id": f"eq.{sh['id']}"})
    audit(c, "receipt.pax", "receipts", receipt_id, after={"pax_ids": wanted})
    recompute_flags(c.svc, claim)
    return claim_detail(claim["id"], c)


@app.post("/api/claims/{claim_id}/confirmations")
def set_confirmations(claim_id: str, body: S.ConfirmationsIn, c: Ctx = Depends(ctx)):
    """Confirm or un-confirm several values at once while the claim is a draft."""
    limit(c, "write")
    claim = get_claim(c, claim_id, owner=True, draft=True)
    recs = {r["id"]: r for r in load_receipts(c.svc, claim_id)}
    skipped = []
    for it in body.items:
        r = recs.get(it.receipt_id)
        row = r["field_rows"].get(it.field) if r else None
        if not row:
            raise HTTPException(404, "Receipt or field not found on this claim")
        if it.confirmed and row["value"] in (None, "") and it.field not in S.OPTIONAL_AMOUNTS:
            skipped.append(f"{it.field} on {r['fields'].get('merchant') or 'a receipt'} is empty: enter it first")
            continue
        if bool(row["confirmed"]) != it.confirmed:
            c.svc.update("receipt_fields", {"id": f"eq.{row['id']}"},
                         {"confirmed": it.confirmed, "edited_by": c.uid, "edited_at": _now()})
    audit(c, "receipt_field.confirm", "claims", claim_id, after={"items": [i.model_dump() for i in body.items]})
    recompute_flags(c.svc, claim)
    out = claim_detail(claim_id, c)
    out["skipped"] = skipped
    return out


def _remove_files(c: Ctx, paths: list[str]) -> None:
    """Best effort: a stray image must not block deleting the claim record."""
    try:
        c.svc.remove("receipts", [p for p in paths if p])
    except dbm.DbError as e:
        log.warning("could not remove receipt files: %s", e)


@app.delete("/api/claims/{claim_id}")
def delete_claim(claim_id: str, c: Ctx = Depends(ctx)):
    """Owner only, draft only. Never submitted -> deleted with its receipts and images.
    Ever submitted (withdrawn or returned for correction) -> cancelled and kept for the audit trail."""
    limit(c, "write")
    claim = get_claim(c, claim_id, owner=True, draft=True)
    history = c.svc.select("approvals", {"claim_id": f"eq.{claim_id}", "select": "id", "limit": "1"})
    if history or claim.get("ever_submitted"):   # once in the approval chain, never deleted - only cancelled
        c.svc.update("claims", {"id": f"eq.{claim_id}", "status": "eq.draft"},
                     {"status": "cancelled", "cancelled_at": _now()})
        audit(c, "claim.cancel", "claims", claim_id, before={"status": "draft"}, after={"status": "cancelled"})
        return {"result": "cancelled"}
    files = [r["file_path"] for r in c.svc.select("receipts", {"claim_id": f"eq.{claim_id}", "select": "file_path"})]
    c.svc.delete("claims", {"id": f"eq.{claim_id}", "status": "eq.draft"})  # receipts, flags, pax... cascade
    _remove_files(c, files)
    audit(c, "claim.delete", "claims", claim_id, before={"purpose": claim["purpose"], "receipts": len(files)})
    return {"result": "deleted"}


@app.post("/api/claims/{claim_id}/withdraw")
def withdraw_claim(claim_id: str, c: Ctx = Depends(ctx)):
    """Owner pulls a submitted claim back to draft before the manager has decided."""
    limit(c, "write")
    claim = get_claim(c, claim_id, owner=True)
    if claim["status"] != "submitted":
        raise HTTPException(409, "Only claims still waiting for the manager can be withdrawn")
    rows = c.svc.update("claims", {"id": f"eq.{claim_id}", "status": "eq.submitted"},
                        {"status": "draft", "submitted_at": None, "total_idr": None, "total_report": None,
                         "needs_division_head": None, "policy_version_id": None})
    if not rows:
        raise HTTPException(409, "The manager has just acted on this claim. Refresh the page.")
    audit(c, "claim.withdraw", "claims", claim_id, before={"status": "submitted"}, after={"status": "draft"})
    return claim_detail(claim_id, c)


# ---------------- submit & approve ----------------
@app.post("/api/claims/{claim_id}/submit")
def submit(claim_id: str, c: Ctx = Depends(ctx)):
    limit(c, "write")
    claim = get_claim(c, claim_id, owner=True, draft=True)
    fx = make_fx(c.svc)
    recompute_flags(c.svc, claim, fx)
    recs = load_receipts(c.svc, claim_id)
    for r in recs:
        if r["splits"]:
            pct = [Decimal(str(s["percent"])) for s in r["splits"] if s["percent"] is not None]
            amt = [Decimal(str(s["amount"])) for s in r["splits"] if s["amount"] is not None]
            conv = r["conversions"].get(claim["report_currency"])
            if pct and abs(sum(pct) - 100) > Decimal("0.01"):
                raise HTTPException(422, "A receipt's percent splits do not total 100")
            if amt and conv and abs(sum(amt) - Decimal(str(conv["converted_amount"]))) > Decimal("0.01"):
                raise HTTPException(422, "A receipt's amount splits do not equal its converted total")
    total_idr = sum((Decimal(str(r["conversions"]["IDR"]["converted_amount"])) for r in recs
                     if "IDR" in r["conversions"]), Decimal(0))
    total_rep = sum((Decimal(str(r["conversions"][claim["report_currency"]]["converted_amount"])) for r in recs
                     if claim["report_currency"] in r["conversions"]), Decimal(0))
    c.svc.rpc("submit_claim", {"p_claim": claim_id, "p_actor": c.uid, "p_total_idr": str(total_idr),
                               "p_total_report": str(total_rep)})
    return claim_detail(claim_id, c)


@app.post("/api/claims/{claim_id}/decision")
def decide(claim_id: str, body: S.DecisionIn, c: Ctx = Depends(ctx)):
    limit(c, "write")
    get_claim(c, claim_id)
    c.svc.rpc("decide_claim", {"p_claim": claim_id, "p_actor": c.uid, "p_decision": body.decision,
                               "p_comment": clean_text(body.comment, 1000)})
    return claim_detail(claim_id, c)


@app.get("/api/claims/{claim_id}/export")
def export(claim_id: str, format: str = "csv", c: Ctx = Depends(ctx)):
    if format not in ("csv", "pdf"):
        raise HTTPException(422, "format must be csv or pdf")
    d = claim_detail(claim_id, c)
    pax = {p["id"]: p for p in d["pax"]}
    for r in d["receipts"]:
        r["flags"] = [f for f in d["flags"] if f["receipt_id"] == r["id"]]
        r["shares"] = [{"name": pax[s["pax_id"]]["name"], "department": pax[s["pax_id"]]["department"],
                        "share": f"{s['percent']}%" if s["percent"] is not None else s["amount"]}
                       for s in r["splits"] if s["pax_id"] in pax]
        on = r.get("pax_ids") or list(pax)
        r["pax_names"] = [f"{pax[i]['name']} ({pax[i]['department']})" for i in on if i in pax]
    claim = {**d["claim"], "policy_version_no": d["policy_version_no"]}
    name = f"claim-{claim_id[:8]}"
    if format == "csv":
        return Response(to_csv(claim, d["receipts"]), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
    return Response(to_pdf(claim, d["receipts"], d["pax"], d["approvals"], d["owner"] or {}),
                    media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'})


# ---------------- dashboard & Q&A ----------------
@app.get("/api/dashboard/summary")
def summary(c: Ctx = Depends(ctx)):
    """Spending in IDR by category, by week (Monday-Sunday) and by month, each split by category.
    Sums are done here in Decimal; the browser only draws them."""
    from datetime import timedelta

    facts = c.usr.select("v_receipt_facts", {"select": "*"})  # RLS-scoped
    by_cat: dict[str, Decimal] = {}
    weeks: dict[date, dict[str, Decimal]] = {}
    months: dict[str, dict[str, Decimal]] = {}
    for f in facts:
        if f.get("total_idr") is None or not f.get("receipt_date") or f.get("claim_status") == "cancelled":
            continue
        amt = Decimal(str(f["total_idr"]))
        cat = f.get("category") or "other"
        d = date.fromisoformat(f["receipt_date"])
        by_cat[cat] = by_cat.get(cat, Decimal(0)) + amt
        monday = d - timedelta(days=d.weekday())
        weeks.setdefault(monday, {})[cat] = weeks.setdefault(monday, {}).get(cat, Decimal(0)) + amt
        mk = f"{d.year}-{d.month:02d}"
        months.setdefault(mk, {})[cat] = months.setdefault(mk, {}).get(cat, Decimal(0)) + amt

    def split(cats: dict[str, Decimal]) -> dict:
        return {"total": str(sum(cats.values(), Decimal(0))), "by_category": {k: str(v) for k, v in sorted(cats.items())}}

    return {"currency": "IDR",
            "by_category": [{"category": k, "total": str(v)} for k, v in sorted(by_cat.items())],
            "by_week": [{"week_start": m.isoformat(), "week_end": (m + timedelta(days=6)).isoformat(), **split(v)}
                        for m, v in sorted(weeks.items())],
            "by_month": [{"month": k, **split(v)} for k, v in sorted(months.items())]}


@app.post("/api/ask")
def ask(body: S.AskIn, c: Ctx = Depends(ctx)):
    limit(c, "ask")
    llm = _llm()
    f = parse_question(None if isinstance(llm, MockLLM) else llm, clean_text(body.question, 500), date.today())
    facts = c.usr.select("v_receipt_facts", {"select": "*"})  # RLS scope always applies (§15.3 LLM02)
    result = answer(f, facts)
    c.svc.insert("spending_queries", {"user_id": c.uid, "question": clean_text(body.question, 500),
                                      "structured_filter": f.model_dump(mode="json"), "sql_template": f.template,
                                      "result_value": result["value"] if f.template != "count_receipts" else None,
                                      "receipt_ids": result["receipt_ids"]})
    return {**result, "filter": f.model_dump(mode="json")}


# ---------------- policy ----------------
def need_role(c: Ctx, *roles: str) -> None:
    if c.role not in roles:
        raise HTTPException(403, "Your role cannot do this")


@app.get("/api/policy/active")
def policy_active(c: Ctx = Depends(ctx)):
    v, rules = active_policy(c.svc)
    return {"version": v, "rules": rules}


@app.post("/api/policy/documents")
async def upload_policy(c: Ctx = Depends(ctx), file: UploadFile = File(...),
                        title: str = Form("Travel & Expense Policy"), doc_version: str = Form(...)):
    need_role(c, "finance_officer")
    limit(c, "write")
    data = await file.read(4_000_001)
    if len(data) > 4_000_000:
        raise HTTPException(413, "Policy document must be under 4 MB")
    if data.startswith(b"PK\x03\x04"):
        kind, ctype = "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif data.startswith(b"%PDF-"):
        kind, ctype = "pdf", "application/pdf"
    else:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(422, "Upload a DOCX, PDF or Markdown file")
        kind, ctype = "md", "text/markdown"
    path = f"{uuid.uuid4().hex}.{kind}"
    c.svc.upload("policies", path, data, ctype)
    doc = c.svc.insert("policy_documents", {"title": clean_text(title, 120), "doc_version": clean_text(doc_version, 20),
                                            "file_path": path, "sha256": sha256(data), "uploaded_by": c.uid})[0]
    audit(c, "policy.document.upload", "policy_documents", doc["id"])
    return doc


@app.post("/api/policy/conversions")
def start_conversion(body: S.ConversionStart, c: Ctx = Depends(ctx)):
    need_role(c, "finance_officer")
    limit(c, "convert")
    need_uuid(body.document_id)
    doc = c.svc.one("policy_documents", {"id": f"eq.{body.document_id}", "select": "*"})
    if not doc:
        raise HTTPException(404, "Document not found")
    llm = _llm()
    if isinstance(llm, MockLLM):
        raise HTTPException(503, "The Policy Converter needs an AI provider (set GEMINI_API_KEY)")
    s = get_settings()
    data = c.svc.download("policies", doc["file_path"], 4_000_000)
    sections = parse_document(data, doc["file_path"].rsplit(".", 1)[-1])
    run = c.svc.insert("policy_conversion_runs", {"document_id": doc["id"], "started_by": c.uid,
                                                  "model": llm.name, "prompt_version": s.converter_prompt_version,
                                                  "status": "running", "sections_total": len(sections)})[0]
    try:
        _, rules = active_policy(c.svc)
        out = convert_document(llm, sections, rules)
    except Exception:
        c.svc.update("policy_conversion_runs", {"id": f"eq.{run['id']}"}, {"status": "failed",
                                                                         "error": "conversion failed"})
        raise
    if out["candidates"]:
        c.svc.insert("policy_rule_candidates", [{
            "run_id": run["id"], **{k: x[k] for k in ("rule_key", "rule_type", "params", "clause_ref", "source_quote",
                                                     "confidence", "numbers_verified", "diff_status")}}
            for x in out["candidates"]])
    c.svc.update("policy_conversion_runs", {"id": f"eq.{run['id']}"},
                 {"status": "completed", "sections_parsed": out["sections_parsed"], "finished_at": _now()})
    audit(c, "policy.convert", "policy_conversion_runs", run["id"])
    return {"run_id": run["id"], "unmapped": out["unmapped"]}


@app.get("/api/policy/conversions/{run_id}")
def get_conversion(run_id: str, c: Ctx = Depends(ctx)):
    need_role(c, "finance_officer", "finance_manager")
    need_uuid(run_id)
    run = c.svc.one("policy_conversion_runs", {"id": f"eq.{run_id}", "select": "*"})
    if not run:
        raise HTTPException(404, "Run not found")
    cands = c.svc.select("policy_rule_candidates", {"run_id": f"eq.{run_id}", "select": "*",
                                                    "order": "diff_status.asc,rule_key.asc"})
    return {"run": run, "candidates": cands}


@app.patch("/api/policy/candidates/{cand_id}")
def review_candidate(cand_id: str, body: S.CandidateReview, c: Ctx = Depends(ctx)):
    need_role(c, "finance_officer")
    need_uuid(cand_id)
    cand = c.svc.one("policy_rule_candidates", {"id": f"eq.{cand_id}", "select": "*"})
    if not cand:
        raise HTTPException(404, "Candidate not found")
    values: dict = {"reviewed_by": c.uid, "reviewed_at": _now()}
    if body.action == "edit":
        ok, err = validate_params(cand["rule_type"], body.params or {})
        if not ok:
            raise HTTPException(422, f"Invalid rule: {err}")
        values |= {"params": body.params, "review_status": "edited"}
    elif body.action == "accept":
        if not cand["numbers_verified"] and cand["diff_status"] != "removed":
            raise HTTPException(422, "Numbers are not verified against the document. Edit the rule to accept it.")
        values["review_status"] = "accepted"
    else:
        values["review_status"] = "rejected"
    return c.svc.update("policy_rule_candidates", {"id": f"eq.{cand_id}"}, values)[0]


@app.post("/api/policy/change-requests")
def create_change_request(body: S.ChangeRequestIn, c: Ctx = Depends(ctx)):
    need_role(c, "finance_officer")
    need_uuid(body.run_id)
    cands = c.svc.select("policy_rule_candidates", {"run_id": f"eq.{body.run_id}", "select": "*"})
    if not cands:
        raise HTTPException(404, "Run not found or empty")
    if any(x["review_status"] == "pending" for x in cands):
        raise HTTPException(409, "Review every candidate before submitting")
    _, active = active_policy(c.svc)
    active_by_key = {r["rule_key"]: r for r in active}
    rules = []
    for x in cands:
        keep_old = x["diff_status"] == "removed" and x["review_status"] == "rejected"
        add_new = x["review_status"] in ("accepted", "edited") and x["diff_status"] != "removed"
        if keep_old and x["rule_key"] in active_by_key:
            a = active_by_key[x["rule_key"]]
            rules.append({k: a[k] for k in ("rule_key", "rule_type", "params", "clause_ref", "source_quote")})
        elif add_new:
            rules.append({k: x[k] for k in ("rule_key", "rule_type", "params", "clause_ref", "source_quote")})
        elif x["review_status"] == "rejected" and x["rule_key"] in active_by_key and x["diff_status"] != "removed":
            a = active_by_key[x["rule_key"]]  # rejected change: keep the current rule
            rules.append({k: a[k] for k in ("rule_key", "rule_type", "params", "clause_ref", "source_quote")})
    versions = c.svc.select("policy_versions", {"select": "version_no", "order": "version_no.desc", "limit": "1"})
    run = c.svc.one("policy_conversion_runs", {"id": f"eq.{body.run_id}", "select": "document_id"})
    v = c.svc.insert("policy_versions", {"version_no": (versions[0]["version_no"] + 1) if versions else 1,
                                         "document_id": run["document_id"], "status": "pending"})[0]
    if rules:
        c.svc.insert("policy_rules", [{**r, "policy_version_id": v["id"]} for r in rules])
    cr = c.svc.insert("policy_change_requests", {"run_id": body.run_id, "proposed_version_id": v["id"],
                                                 "proposed_by": c.uid})[0]
    audit(c, "policy.propose", "policy_change_requests", cr["id"])
    return cr


@app.get("/api/policy/change-requests")
def list_change_requests(c: Ctx = Depends(ctx)):
    need_role(c, "finance_officer", "finance_manager")
    crs = c.svc.select("policy_change_requests", {"select": "*", "order": "created_at.desc", "limit": "20"})
    for cr in crs:
        cr["rules"] = c.svc.select("policy_rules", {"policy_version_id": f"eq.{cr['proposed_version_id']}",
                                                    "select": "rule_key,rule_type,params,clause_ref"})
    _, active = active_policy(c.svc)
    return {"change_requests": crs, "active": active}


@app.post("/api/policy/change-requests/{cr_id}/decision")
def decide_change(cr_id: str, body: S.DecisionIn, c: Ctx = Depends(ctx)):
    need_role(c, "finance_manager")
    need_uuid(cr_id)
    if body.decision == "returned":
        raise HTTPException(422, "Policy changes are approved or rejected")
    return c.svc.rpc("decide_policy_change", {"p_cr": cr_id, "p_actor": c.uid, "p_decision": body.decision,
                                              "p_comment": clean_text(body.comment, 1000)})


# ---------------- demo maintenance ----------------
@app.get("/api/cron/reset")
def cron_reset(authorization: Annotated[str | None, Header()] = None):
    """Nightly demo reset, called by Vercel Cron with `Authorization: Bearer $CRON_SECRET`."""
    import hmac
    import os

    secret = os.environ.get("CRON_SECRET", "")
    if not secret or not hmac.compare_digest(authorization or "", f"Bearer {secret}"):
        raise HTTPException(401, "Unauthorized")
    try:
        from .lib.demo_seed import reset_demo
    except ImportError:
        from lib.demo_seed import reset_demo  # type: ignore
    reset_demo(dbm.service())
    return {"ok": True}
