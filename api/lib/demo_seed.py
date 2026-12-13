"""Demo data: users per role, policy v1.3 as version 1, and pre-filled claims for the dashboard.

Used by scripts/seed.py (first setup) and the nightly reset endpoint. Demo rates below are fixed
sample values marked source="demo-seed"; live claims always use the Frankfurter API.
"""
from __future__ import annotations

import os
from datetime import date, timedelta

import httpx

from .config import get_settings
from .db import Rest
from .seed_policy import build_rules

DEMO_USERS = [
    # key, name, role, grade, department, manager key
    ("manager", "Maya Putri", "manager", "B", "Operations", None),
    ("traveller", "Tari Wijaya", "traveller", "C", "Operations", "manager"),
    ("division_head", "Dewi Santoso", "division_head", "A", "Operations", None),
    ("finance_officer", "Fajar Nugroho", "finance_officer", "B", "Finance", None),
    ("finance_manager", "Fitri Lestari", "finance_manager", "A", "Finance", None),
]
DEMO_DOMAIN = "demo.expensecapture.app"
DEMO_RATES = {"SGD": "12270.00", "MYR": "3700.00", "IDR": "1"}


def demo_email(key: str) -> str:
    return f"{key.replace('_', '.')}@{DEMO_DOMAIN}"


def ensure_users(svc: Rest, password: str) -> dict[str, str]:
    s = get_settings()
    h = {"apikey": s.supabase_service_key, "Authorization": f"Bearer {s.supabase_service_key}"}
    existing = httpx.get(f"{s.supabase_url}/auth/v1/admin/users", headers=h, params={"per_page": 200},
                         timeout=15).json().get("users", [])
    by_email = {u["email"]: u["id"] for u in existing}
    ids: dict[str, str] = {}
    for key, *_ in DEMO_USERS:
        email = demo_email(key)
        if email not in by_email:
            r = httpx.post(f"{s.supabase_url}/auth/v1/admin/users", headers=h, timeout=15,
                           json={"email": email, "password": password, "email_confirm": True})
            r.raise_for_status()
            by_email[email] = r.json()["id"]
        else:  # reset password nightly so the demo cannot be locked out
            httpx.put(f"{s.supabase_url}/auth/v1/admin/users/{by_email[email]}", headers=h, timeout=15,
                      json={"password": password})
        ids[key] = by_email[email]
    for key, name, role, grade, dept, mgr in DEMO_USERS:
        svc.upsert("profiles", {"id": ids[key], "name": name, "email": demo_email(key), "role": role, "grade": grade,
                                "department": dept, "manager_id": ids[mgr] if mgr else None}, "id")
    return ids


def ensure_policy(svc: Rest) -> str:
    v1 = svc.one("policy_versions", {"version_no": "eq.1", "select": "*"})
    if not v1:
        v1 = svc.insert("policy_versions", {"version_no": 1, "status": "active",
                                            "effective_from": "2027-01-01"})[0]
        svc.insert("policy_rules", [{**r, "policy_version_id": v1["id"]} for r in build_rules()])
    return v1["id"]


def _receipt(svc: Rest, claim_id: str, owner: str, n: int, merchant, day, total, cur, cat, report_cur, items=()):
    r = svc.insert("receipts", {"claim_id": claim_id, "file_path": f"{owner}/{claim_id}/demo-{n}.jpg",
                                "file_type": "jpg", "file_size_bytes": 1000, "status": "done", "language": "en",
                                "quality": {"is_readable": True, "issues": []}, "model": "demo-seed",
                                "prompt_version": "seed"})[0]
    vals = {"merchant": merchant, "date": day, "total": str(total), "currency": cur, "tax": None, "category": cat}
    svc.insert("receipt_fields", [{"receipt_id": r["id"], "field": k, "ai_value": v, "value": v,
                                   "confidence": 0.95 if v is not None else 0.2,
                                   "level": "high" if v is not None else "low", "confirmed": True,
                                   "source_text": v, "reason": None if v is not None else "not shown"}
                                  for k, v in vals.items()])
    if items:
        svc.insert("line_items", [{"receipt_id": r["id"], "description_en": en, "description_original": orig,
                                   "amount": amt, "confidence": 0.9} for en, orig, amt in items])
    convs = []
    for target in sorted({report_cur, "IDR"}):
        rate = float(DEMO_RATES[cur]) / float(DEMO_RATES[target])
        convs.append({"receipt_id": r["id"], "target": target, "rate": f"{rate:.6f}", "rate_date": day,
                      "source": "demo-seed", "converted_amount": f"{float(total) * rate:.2f}"})
    svc.insert("receipt_conversions", convs)
    return r


def seed_claims(svc: Rest, ids: dict[str, str]) -> None:
    t = ids["traveller"]
    today = date.today()
    d = lambda n: (today - timedelta(days=n)).isoformat()  # noqa: E731
    specs = [
        ("Regional partner meeting, Singapore", d(20), d(17), ["singapore"], ["SG"], "SGD", "approved", [
            ("Toast Box", d(19), "18.50", "SGD", "meals", [("Kaya toast set", None, 8.5), ("Laksa", None, 10)]),
            ("Grab", d(19), "24.30", "SGD", "transport", ()),
            ("Hotel Boss", d(17), "690.00", "SGD", "lodging", ()),
            ("Ya Kun", d(18), "12.80", "SGD", "meals", ()),
        ]),
        ("Vendor audit, Surabaya", d(12), d(10), ["surabaya"], ["ID"], "IDR", "submitted", [
            ("Rawon Setan", d(11), "85000", "IDR", "meals", [("Beef black soup", "Rawon daging", 55000),
                                                               ("Iced tea", "Es teh manis", 30000)]),
            ("Blue Bird", d(11), "145000", "IDR", "transport", ()),
            ("Hotel Majapahit", d(10), "1500000", "IDR", "lodging", ()),
        ]),
        ("Trade show, Kuala Lumpur", d(6), d(4), ["kuala_lumpur"], ["MY"], "MYR", "manager_approved", [
            ("Nasi Kandar Pelita", d(5), "38.00", "MYR", "meals", [("Mixed rice", "Nasi kandar campur", 28),
                                                                    ("Pulled milk tea", "Teh tarik", 10)]),
            ("LRT / Touch 'n Go", d(5), "22.40", "MYR", "transport", ()),
        ]),
    ]
    for purpose, start, end, dests, countries, cur, status, recs in specs:
        c = svc.insert("claims", {"owner_id": t, "purpose": purpose, "trip_start": start, "trip_end": end,
                                  "destinations": dests, "countries": countries, "report_currency": cur,
                                  "pax_count": 1})[0]
        for i, (m, day, total, rc, cat, items) in enumerate(recs):
            _receipt(svc, c["id"], t, i, m, day, total, rc, cat, cur, items)
        rows = svc.select("receipt_conversions", {"select": "target,converted_amount",
                                                  "receipt_id": "in.(" + ",".join(
                                                      x["id"] for x in svc.select("receipts", {"claim_id": f"eq.{c['id']}", "select": "id"})) + ")"})
        tot_idr = sum(float(x["converted_amount"]) for x in rows if x["target"] == "IDR")
        tot_rep = sum(float(x["converted_amount"]) for x in rows if x["target"] == cur)
        svc.rpc("submit_claim", {"p_claim": c["id"], "p_actor": t, "p_total_idr": f"{tot_idr:.2f}",
                                 "p_total_report": f"{tot_rep:.2f}"})
        if status in ("manager_approved", "approved"):
            svc.rpc("decide_claim", {"p_claim": c["id"], "p_actor": ids["manager"], "p_decision": "approved",
                                     "p_comment": None})
        if status == "approved":
            if svc.one("claims", {"id": f"eq.{c['id']}", "select": "status"})["status"] == "manager_approved":
                svc.rpc("decide_claim", {"p_claim": c["id"], "p_actor": ids["division_head"],
                                         "p_decision": "approved", "p_comment": None})
            svc.rpc("decide_claim", {"p_claim": c["id"], "p_actor": ids["finance_officer"],
                                     "p_decision": "approved", "p_comment": "OK"})


def reset_demo(svc: Rest, password: str | None = None) -> None:
    password = password or os.environ["DEMO_PASSWORD"]
    ids = ensure_users(svc, password)
    # wipe demo activity (receipts, fields, flags etc. cascade from claims)
    svc.delete("claims", {"id": "not.is.null"})
    svc.delete("spending_queries", {"id": "not.is.null"})
    svc.delete("policy_change_requests", {"id": "not.is.null"})
    svc.delete("policy_conversion_runs", {"id": "not.is.null"})
    v1 = ensure_policy(svc)
    svc.update("policy_versions", {"id": f"eq.{v1}"}, {"status": "superseded"})
    svc.delete("policy_versions", {"version_no": "gt.1"})
    svc.update("policy_versions", {"id": f"eq.{v1}"}, {"status": "active"})
    svc.delete("policy_documents", {"id": "not.is.null"})
    seed_claims(svc, ids)
