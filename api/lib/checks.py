"""Claim-level duplicate detection (PRD US4, policy §3.6)."""
from __future__ import annotations

import re


def _norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _hamming(a: str, b: str) -> int:
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except ValueError:
        return 10_000


def _same_image(a: str | None, b: str | None) -> bool:
    """Near-identical image (re-saved / re-compressed copy). Hashes of different sizes are not compared.
    Limit: ~3% of bits (4 of 64, 7 of 256); different receipts measured >= 13% apart on the sample sets."""
    if not a or not b or len(a) != len(b):
        return False
    return _hamming(a, b) <= max(4, int(len(a) * 4 * 0.03))


def find_duplicates(receipts: list[dict]) -> dict[str, list[str]]:
    """receipts: [{id, sha256, phash, merchant, date, total}]. Returns {receipt_id: [duplicate ids]}."""
    dups: dict[str, list[str]] = {}
    for i, a in enumerate(receipts):
        for b in receipts[i + 1:]:
            same_file = a.get("sha256") and a.get("sha256") == b.get("sha256")
            similar_img = _same_image(a.get("phash"), b.get("phash"))
            same_fields = (all(a.get(k) for k in ("merchant", "date", "total"))
                           and _norm(a["merchant"]) == _norm(b.get("merchant"))
                           and a["date"] == b.get("date") and str(a["total"]) == str(b.get("total")))
            if same_file or similar_img or same_fields:
                dups.setdefault(a["id"], []).append(b["id"])
                dups.setdefault(b["id"], []).append(a["id"])
    return dups
