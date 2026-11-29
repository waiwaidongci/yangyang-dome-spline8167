from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.principal import current_user, require
from src.schemas.exposure import (
    ClaimInput, ClaimItem, ClipInput, ClipItem, ClipReadback, CurveInput, CurveItem, ReceiptInput,
    ReceiptItem, SegmentInput, SegmentItem,
)
from src.services import exposure


router = APIRouter(prefix="/exposure", tags=["Exposure budget"])


@router.post("/curves", response_model=CurveItem, status_code=201)
def publish_curve(data: CurveInput, user=Depends(require(Role.REVIEWER))):
    return exposure.register_curve(data.run_id, user["id"])


@router.get("/curves", response_model=list[CurveItem])
def list_curves(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return exposure.list_curves(limit, offset)


@router.get("/segments", response_model=list[SegmentItem])
def list_segments(_user=Depends(current_user)):
    return exposure.list_segments()


@router.put("/segments/{segment_id}", response_model=SegmentItem)
def define_segment(segment_id: str, data: SegmentInput, user=Depends(require(Role.REVIEWER))):
    if not write_allowed(f"segment:{user['id']}", 60):
        raise Problem(429, "segment_limited", "Segment quota reached.")
    return exposure.upsert_segment(segment_id, data, user["id"])


@router.get("/clips", response_model=list[ClipItem])
def list_clips(
    status: Literal["pending", "claimed", "settled"] | None = None,
    _user=Depends(current_user),
):
    return exposure.list_clips(status)


@router.post("/clips", response_model=ClipItem, status_code=201)
def create_clip(data: ClipInput, user=Depends(require(Role.REVIEWER))):
    if not write_allowed(f"clip:{user['id']}", 120):
        raise Problem(429, "clip_limited", "Clip quota reached.")
    return exposure.create_clip(data, user["id"])


@router.get("/clips/{clip_no}", response_model=ClipReadback)
def read_clip(clip_no: int, _user=Depends(current_user)):
    return exposure.read_clip(clip_no)


@router.post("/claims", response_model=ClaimItem, status_code=201)
def claim(
    data: ClaimInput,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=96)],
    user=Depends(require(Role.ANALYST)),
):
    if not write_allowed(f"claim:{user['id']}", 30):
        raise Problem(429, "claim_limited", "Claim quota reached.")
    return exposure.claim(data, user["id"], key)


@router.post("/receipts", response_model=ReceiptItem)
def settle(data: ReceiptInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"receipt:{user['id']}", 120):
        raise Problem(429, "receipt_limited", "Receipt quota reached.")
    return exposure.settle(data, user["id"])


@router.get("/budget")
def budget(_user=Depends(current_user)):
    return exposure.budget()
