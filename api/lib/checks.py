"""Claim-level duplicate detection (PRD US4, policy §3.6)."""
from __future__ import annotations

import re


def _norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _hamming(a: str, b: str) -> int:
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except ValueError:
        return 64


def find_duplicates(receipts: list[dict]) -> dict[str, list[str]]:
    """receipts: [{id, sha256, phash, merchant, date, total}]. Returns {receipt_id: [duplicate ids]}."""
    dups: dict[str, list[str]] = {}
    for i, a in enumerate(receipts):
        for b in receipts[i + 1:]:
            same_file = a.get("sha256") and a.get("sha256") == b.get("sha256")
            similar_img = a.get("phash") and b.get("phash") and _hamming(a["phash"], b["phash"]) <= 4
            same_fields = (all(a.get(k) for k in ("merchant", "date", "total"))
                           and _norm(a["merchant"]) == _norm(b.get("merchant"))
                           and a["date"] == b.get("date") and str(a["total"]) == str(b.get("total")))
            if same_file or similar_img or same_fields:
                dups.setdefault(a["id"], []).append(b["id"])
                dups.setdefault(b["id"], []).append(a["id"])
    return dups
