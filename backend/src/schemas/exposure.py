from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SegmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    start_deg: float = Field(ge=0, le=88)
    end_deg: float = Field(gt=0, le=88)
    cap_exposure_cd_s_m2: float = Field(ge=0)


class SegmentItem(BaseModel):
    segment_id: str
    start_deg: float
    end_deg: float
    cap_exposure_cd_s_m2: float
    created_at: datetime
    updated_at: datetime


class ClipInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    segment_id: str = Field(min_length=1, max_length=64)
    angle_start_deg: float = Field(ge=0, le=88)
    angle_end_deg: float = Field(gt=0, le=88)
    original_duration_s: float = Field(gt=0, le=100000)
    floor_duration_s: float = Field(gt=0, le=100000)


class ClipItem(BaseModel):
    clip_id: UUID
    clip_no: int
    label: str
    segment_id: str
    angle_start_deg: float
    angle_end_deg: float
    original_duration_s: float
    floor_duration_s: float
    status: Literal["pending", "claimed", "settled"]
    created_at: datetime


class CurveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: UUID


class CurveItem(BaseModel):
    version: int
    run_id: UUID
    degree: int
    knots: list[float]
    coefficients: list[float]
    created_at: datetime


class FrozenCurve(BaseModel):
    version: int
    degree: int
    knots: list[float]
    coefficients: list[float]


class GrantItem(BaseModel):
    clip_id: UUID
    clip_no: int
    label: str
    claim_id: UUID
    curve: FrozenCurve
    granted_duration_s: float
    reserved_exposure_cd_s_m2: float
    actual_duration_s: float | None
    settled_exposure_cd_s_m2: float | None
    claimed_at: datetime
    settled_at: datetime | None


class ClipReadback(BaseModel):
    clip: ClipItem
    grant: GrantItem | None
    current_plan: dict[str, Any] | None


class ClaimInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    count: int = Field(ge=1, le=500)
    segment_id: str | None = Field(default=None, min_length=1, max_length=64)


class ClaimItem(BaseModel):
    claim_id: UUID
    requested_count: int
    created_at: datetime
    grants: list[GrantItem]
    budget: dict[str, Any]


class ReceiptInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)
    clip_no: int = Field(ge=1)
    actual_duration_s: float = Field(ge=0, le=100000)


class ReceiptItem(BaseModel):
    grant: GrantItem
    budget: dict[str, Any]
