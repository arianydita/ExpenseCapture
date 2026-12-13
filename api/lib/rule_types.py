"""Typed params per policy rule_type (PRD §8.2). Used to validate seeded and converted rules."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

Grade = Literal["A", "B", "C"]
Currency = str  # validated by regex below


class _P(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PerDiem(_P):
    scope: Literal["domestic"]
    province: str
    out_of_town: Optional[float] = None
    in_town: Optional[float] = None
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class PerDiemReduction(_P):
    trigger: str
    percent: float = Field(gt=0, le=100)


class MealProvidedDeduction(_P):
    meals: list[Literal["breakfast", "lunch", "dinner"]]
    percent_each: float = Field(gt=0, le=100)


class MaxPerNight(_P):
    location: str
    grade: Grade
    amount: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class MaxPerDay(_P):
    country: str = Field(pattern=r"^[A-Z]{2}$")
    category: Literal["meals", "lodging", "transport", "communication", "other"]
    grade: Grade
    amount: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class MealPerDiemIntl(_P):
    country: str = Field(pattern=r"^[A-Z]{2}$")
    grade: Grade
    amount: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    covers: list[Literal["breakfast", "lunch", "dinner"]]


class BreakfastAllowance(_P):
    country: str = Field(pattern=r"^[A-Z]{2}$")
    grade: Grade
    amount: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    condition: str


class DailyCeiling(_P):
    country: str = Field(pattern=r"^[A-Z]{2}$")
    amount: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class BlockedItem(_P):
    keywords: list[str] = Field(min_length=1)
    action: Literal["flag", "reject"]


class ReceiptThreshold(_P):
    amount: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class ApprovalThreshold(_P):
    amount: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    extra_step: Literal["division_head"]
    or_international: bool


class SubmissionDeadline(_P):
    months_after_start: int = Field(ge=0)
    days_after_end: int = Field(ge=0)


class ClaimLimits(_P):
    max_receipts: int = Field(gt=0)
    max_file_bytes: int = Field(gt=0)
    types: list[Literal["jpg", "png", "pdf"]]


class PaxRequirement(_P):
    min_pax_for_details: int = Field(ge=1)
    required_fields: list[Literal["name", "department"]]


class DataAllowance(_P):
    grade: Grade
    amount: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    period: Literal["month"]


class FxSource(_P):
    provider: Literal["frankfurter"]
    date_basis: Literal["receipt_date"]
    fallback: Literal["previous_published"]


RULE_TYPES: dict[str, type[_P]] = {
    "per_diem": PerDiem,
    "per_diem_reduction": PerDiemReduction,
    "meal_provided_deduction": MealProvidedDeduction,
    "max_per_night": MaxPerNight,
    "max_per_day": MaxPerDay,
    "meal_per_diem_intl": MealPerDiemIntl,
    "breakfast_allowance": BreakfastAllowance,
    "daily_ceiling": DailyCeiling,
    "blocked_item": BlockedItem,
    "receipt_threshold": ReceiptThreshold,
    "approval_threshold": ApprovalThreshold,
    "submission_deadline": SubmissionDeadline,
    "claim_limits": ClaimLimits,
    "pax_requirement": PaxRequirement,
    "data_allowance": DataAllowance,
    "fx_source": FxSource,
}


def validate_params(rule_type: str, params: dict) -> tuple[bool, str | None]:
    model = RULE_TYPES.get(rule_type)
    if model is None:
        return False, f"unknown rule_type {rule_type!r}"
    try:
        model.model_validate(params)
        return True, None
    except ValidationError as e:
        return False, e.errors()[0]["msg"]
