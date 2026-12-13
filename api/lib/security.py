"""Security helpers (PRD §15)."""
from __future__ import annotations

import hashlib
import io
import re

MAX_RECEIPT_BYTES = 1_048_576
ALLOWED_TYPES = {"jpg": "image/jpeg", "png": "image/png", "pdf": "application/pdf"}
_MAGIC = {"jpg": (b"\xff\xd8\xff",), "png": (b"\x89PNG\r\n\x1a\n",), "pdf": (b"%PDF-",)}
_CSV_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}


def is_uuid(v: str) -> bool:
    return bool(_UUID.match(v or ""))


def detect_type(data: bytes) -> str | None:
    for t, sigs in _MAGIC.items():
        if any(data.startswith(s) for s in sigs):
            return t
    return None


def check_file(data: bytes, declared: str) -> None:
    """Fail closed: size, declared type and actual content must all agree."""
    if not data:
        raise ValueError("Empty file")
    if len(data) > MAX_RECEIPT_BYTES:
        raise ValueError("File is larger than 1 MB")
    if declared not in ALLOWED_TYPES:
        raise ValueError("Only JPG, PNG or PDF files are accepted")
    actual = detect_type(data)
    if actual != declared:
        raise ValueError("File content does not match its type")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def perceptual_hash(data: bytes, file_type: str) -> str | None:
    """256-bit difference hash (16x16 dHash, 10% border cropped, contrast-normalised) as 64 hex chars,
    computed with Pillow only. It is only trusted to spot the SAME image uploaded again (re-saved or
    re-compressed: distance ~0). Two photos of different receipts can look alike at this scale, so
    re-photographed duplicates are caught by the merchant + date + total rule instead.
    (Replaces imagehash, which pulled ~165 MB of numpy/scipy into the serverless bundle.)"""
    if file_type == "pdf":
        return None
    try:
        from PIL import Image, ImageOps

        n = 16
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im).convert("L")
            w, h = im.size
            im = im.crop((w // 10, h // 10, w - w // 10, h - h // 10))
            im = ImageOps.autocontrast(im, cutoff=2).resize((n + 1, n), Image.Resampling.LANCZOS)
            px = im.tobytes()
        bits = 0
        for row in range(n):
            for col in range(n):
                i = row * (n + 1) + col
                bits = (bits << 1) | (px[i] > px[i + 1])
        return f"{bits:0{n * n // 4}x}"
    except Exception:  # noqa: BLE001 - corrupt images are handled by extraction quality flags
        return None


def csv_safe(value) -> str:
    s = "" if value is None else str(value)
    return "'" + s if s.startswith(_CSV_DANGEROUS) else s


def clean_text(s: str | None, max_len: int) -> str | None:
    if s is None:
        return None
    s = "".join(ch for ch in s if ch == "\n" or ch >= " ")
    return s.strip()[:max_len]
