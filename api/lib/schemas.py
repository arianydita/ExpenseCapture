"""Pydantic models: the single source of truth for model output and API input (PRD §10)."""
from __future__ import annotations

import re
from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

Category = Literal["meals", "lodging", "transport", "communication", "other"]
QualityIssue = Literal["blurry", "cropped", "low_light", "glare", "handwritten", "multiple_receipts",
                       "not_a_receipt", "multi_page", "partially_obscured"]
FIELDS = ("merchant", "date", "total", "currency", "tax", "service", "others", "category")
OPTIONAL_AMOUNTS = ("tax", "service", "others")  # may be absent from a receipt; never flagged as missing


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FieldStr(_Strict):
    value: Optional[str] = None
    confidence: float = Field(ge=0, le=1)
    source_text: Optional[str] = None
    reason: Optional[str] = None


class FieldNum(_Strict):
    value: Optional[float] = None
    confidence: float = Field(ge=0, le=1)
    source_text: Optional[str] = None
    reason: Optional[str] = None


class LineItemOut(_Strict):
    description_en: Optional[str] = None
    description_original: Optional[str] = None
    amount: Optional[float] = None
    confidence: float = Field(ge=0, le=1)


class OtherCharge(_Strict):
    label: Optional[str] = None
    amount: Optional[float] = None
    confidence: float = Field(ge=0, le=1)
    source_text: Optional[str] = None


class Quality(_Strict):
    is_readable: bool
    issues: list[QualityIssue] = []


class ReceiptExtraction(_Strict):
    merchant: FieldStr
    date: FieldStr
    total: FieldNum
    currency: FieldStr
    tax: FieldNum
    service: FieldNum = FieldNum(value=None, confidence=0.0, reason="not returned")
    other_charges: list[OtherCharge] = []
    category: FieldStr
    line_items: list[LineItemOut] = []
    language: str = "en"
    quality: Quality

    @field_validator("date")
    @classmethod
    def _date(cls, f: FieldStr) -> FieldStr:
        if f.value is not None:
            try:
                date.fromisoformat(f.value)
            except ValueError:
                return FieldStr(value=None, confidence=min(f.confidence, 0.3), source_text=f.source_text,
                                reason="date not in YYYY-MM-DD format")
        return f

    @field_validator("currency")
    @classmethod
    def _cur(cls, f: FieldStr) -> FieldStr:
        if f.value is not None and not re.fullmatch(r"[A-Z]{3}", f.value):
            return FieldStr(value=None, confidence=min(f.confidence, 0.3), source_text=f.source_text,
                            reason="currency not an ISO 4217 code")
        return f

    @field_validator("category")
    @classmethod
    def _cat(cls, f: FieldStr) -> FieldStr:
        if f.value is not None and f.value not in Category.__args__:
            return FieldStr(value="other", confidence=min(f.confidence, 0.5), source_text=f.source_text,
                            reason="unknown category mapped to other")
        return f

    @field_validator("total", "tax", "service")
    @classmethod
    def _nonneg(cls, f: FieldNum) -> FieldNum:
        if f.value is not None and f.value < 0:
            return FieldNum(value=None, confidence=0.2, source_text=f.source_text, reason="negative amount")
        return f


# ===== API inputs =====
class PaxIn(_Strict):
    name: str = Field(min_length=1, max_length=120)
    department: str = Field(min_length=1, max_length=120)
    is_claimant: bool = False


class ClaimCreate(_Strict):
    purpose: str = Field(min_length=3, max_length=500)
    trip_start: date
    trip_end: date
    destinations: list[str] = Field(min_length=1, max_length=5)
    report_currency: str = Field(pattern=r"^[A-Z]{3}$")
    pax_count: int = Field(ge=1, le=20)
    pax: list[PaxIn] = []


class UploadSignIn(_Strict):
    claim_id: str
    file_type: Literal["jpg", "png", "pdf"]
    file_size: int = Field(gt=0, le=1_048_576)
    file_name: str = Field(max_length=200)


class FieldEdit(_Strict):
    field: Literal["merchant", "date", "total", "currency", "tax", "service", "others", "category"]
    value: Optional[str] = Field(default=None, max_length=200)
    confirm_only: bool = False


class SplitIn(_Strict):
    pax_id: str
    percent: Optional[float] = Field(default=None, gt=0, le=100)
    amount: Optional[float] = Field(default=None, gt=0)


class SplitsIn(_Strict):
    splits: list[SplitIn] = Field(max_length=20)


class DecisionIn(_Strict):
    decision: Literal["approved", "returned", "rejected"]
    comment: Optional[str] = Field(default=None, max_length=1000)


class AskIn(_Strict):
    question: str = Field(min_length=3, max_length=500)


class CandidateReview(_Strict):
    action: Literal["accept", "reject", "edit"]
    params: Optional[dict] = None


class ConversionStart(_Strict):
    document_id: str


class ChangeRequestIn(_Strict):
    run_id: str


class FlagResolve(_Strict):
    note: Optional[str] = Field(default=None, max_length=300)


class ChatIn(_Strict):
    role: Literal["user", "agent"]
    content: str = Field(min_length=1, max_length=4000)


class PaxEdit(_Strict):
    id: Optional[str] = None
    name: str = Field(min_length=1, max_length=120)
    department: str = Field(min_length=1, max_length=120)
    is_claimant: bool = False


class ClaimUpdate(_Strict):
    purpose: str = Field(min_length=3, max_length=500)
    trip_start: date
    trip_end: date
    destinations: list[str] = Field(min_length=1, max_length=5)
    report_currency: str = Field(pattern=r"^[A-Z]{3}$")
    pax: list[PaxEdit] = Field(default=[], max_length=20)


class ReceiptPaxIn(_Strict):
    pax_ids: list[str] = Field(min_length=1, max_length=20)


class ConfirmItem(_Strict):
    receipt_id: str
    field: Literal["merchant", "date", "total", "currency", "tax", "service", "others", "category"]
    confirmed: bool


class ConfirmationsIn(_Strict):
    items: list[ConfirmItem] = Field(min_length=1, max_length=120)
