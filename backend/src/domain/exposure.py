"""Exposure accounting for a whole planetarium show.

A clip sweeps its own angle range at uniform speed for a fixed number of
seconds. With an approved spline ``L(theta)`` the mean luminance over a clip
range is ``(1/(b-a)) * integral_a^b L(theta) dtheta``, so playing the clip for
``T`` seconds contributes ``mean * T`` exposure (``cd*s/m^2``).

Each angle segment owns a cap on the total exposure of every clip inside it.
Claimed clips keep the curve and duration frozen at claim time and occupy the
budget with that reservation. Settled clips occupy their actual exposure.
Pending clips are re-planned from their original duration with the *current*
curve, using one shared scale factor per segment, so the cap is met with the
least possible shortening.

If re-planning would push any pending clip below its floor duration, the show
stops issuing claims until the budget changes again.
"""
from dataclasses import dataclass, field

import numpy as np
from scipy.interpolate import BSpline


DOMAIN = (0.0, 88.0)
EPSILON = 1e-9
BUDGET_LOCK = 71929


class CurveError(ValueError):
    """The supplied spline cannot be evaluated."""


@dataclass(frozen=True)
class Curve:
    degree: int
    knots: np.ndarray
    coefficients: np.ndarray
    version: int | None = None

    @property
    def domain(self) -> tuple[float, float]:
        return float(self.knots[self.degree]), float(self.knots[-self.degree - 1])

    def mean_luminance(self, start: float, end: float) -> float:
        """Mean fitted luminance over ``[start, end]``, clamped at zero."""
        low, high = self.domain
        if not (low - EPSILON <= start and start < end and end <= high + EPSILON):
            raise CurveError(f"Clip range {start}..{end} leaves the calibrated angle span {low}..{high}.")
        spline = BSpline(self.knots, self.coefficients, self.degree, extrapolate=False)
        integral = spline.antiderivative()
        value = float(integral(end) - integral(start)) / (end - start)
        if not np.isfinite(value):
            raise CurveError("The spline produced a non-finite exposure.")
        return max(value, 0.0)


def build_curve(degree, knots, coefficients, version=None) -> Curve:
    try:
        degree = int(degree)
        vector = np.asarray(knots, dtype=float)
        values = np.asarray(coefficients, dtype=float)
    except (TypeError, ValueError) as error:
        raise CurveError("Spline knots and coefficients must be numeric arrays.") from error
    if vector.ndim != 1 or values.ndim != 1 or len(vector) != len(values) + degree + 1:
        raise CurveError("Spline knot and coefficient counts do not agree.")
    if degree < 1 or len(vector) < 2 * (degree + 1) or np.any(np.diff(vector) < 0):
        raise CurveError("Spline knots must be a non-decreasing clamped sequence.")
    if not (np.all(np.isfinite(vector)) and np.all(np.isfinite(values))):
        raise CurveError("Spline knots and coefficients must be finite.")
    low, high = float(vector[degree]), float(vector[-degree - 1])
    if low >= high:
        raise CurveError("Spline domain is empty.")
    return Curve(degree=degree, knots=vector, coefficients=values, version=version)


@dataclass
class ClipPlan:
    clip_id: str
    clip_no: int
    label: str
    segment_id: str
    start_deg: float
    end_deg: float
    original_duration_s: float
    floor_duration_s: float
    rate: float | None
    planned_duration_s: float | None = None
    planned_exposure: float | None = None

    @property
    def below_floor(self) -> bool:
        return self.planned_duration_s is not None and self.planned_duration_s < self.floor_duration_s - EPSILON

    def public(self) -> dict:
        return {
            "clip_id": self.clip_id,
            "clip_no": self.clip_no,
            "label": self.label,
            "segment_id": self.segment_id,
            "angle_start_deg": round(self.start_deg, 6),
            "angle_end_deg": round(self.end_deg, 6),
            "original_duration_s": round(self.original_duration_s, 6),
            "floor_duration_s": round(self.floor_duration_s, 6),
            "mean_luminance_cd_m2": None if self.rate is None else round(self.rate, 6),
            "planned_duration_s": None if self.planned_duration_s is None else round(self.planned_duration_s, 6),
            "planned_exposure_cd_s_m2": None if self.planned_exposure is None else round(self.planned_exposure, 6),
            "below_floor": self.below_floor,
        }


@dataclass
class SegmentPlan:
    segment_id: str
    start_deg: float
    end_deg: float
    cap_exposure: float
    committed_exposure: float = 0.0
    ratio: float | None = None
    pending: list[ClipPlan] = field(default_factory=list)

    @property
    def remaining_exposure(self) -> float:
        return self.cap_exposure - self.committed_exposure

    @property
    def available_exposure(self) -> float:
        return max(self.remaining_exposure, 0.0)


@dataclass
class Budget:
    curve: Curve | None
    segments: dict[str, SegmentPlan]
    pending: dict[str, ClipPlan]
    reasons: list[dict]

    @property
    def halted(self) -> bool:
        return bool(self.reasons)

    def summary(self) -> dict:
        return {
            "curve_version": None if self.curve is None else self.curve.version,
            "halted": self.halted,
            "halt_reasons": self.reasons,
            "segments": [
                {
                    "segment_id": plan.segment_id,
                    "angle_start_deg": round(plan.start_deg, 6),
                    "angle_end_deg": round(plan.end_deg, 6),
                    "cap_exposure_cd_s_m2": round(plan.cap_exposure, 6),
                    "committed_exposure_cd_s_m2": round(plan.committed_exposure, 6),
                    "remaining_exposure_cd_s_m2": round(plan.remaining_exposure, 6),
                    "scale_ratio": None if plan.ratio is None else round(plan.ratio, 6),
                    "pending": [clip.public() for clip in plan.pending],
                }
                for plan in sorted(self.segments.values(), key=lambda p: (p.start_deg, p.segment_id))
            ],
        }


def plan_budget(segments, clips, grants, curve) -> Budget:
    """Compute the live plan without touching the database.

    ``segments`` and ``clips`` are mapping rows; ``grants`` maps clip id to a
    grant row. Pending durations are derived from ``original_duration_s`` and a
    per-segment scale factor so the cap is never exceeded.
    """
    plans: dict[str, SegmentPlan] = {}
    for segment in segments:
        plans[segment["id"]] = SegmentPlan(
            segment_id=segment["id"],
            start_deg=float(segment["start_deg"]),
            end_deg=float(segment["end_deg"]),
            cap_exposure=float(segment["cap_exposure"]),
        )

    committed = {segment_id: 0.0 for segment_id in plans}
    for clip in clips:
        segment_id = clip["segment_id"]
        if segment_id not in committed:
            continue
        grant = grants.get(clip["id"])
        if clip["status"] == "claimed" and grant is not None and grant["settled_at"] is None:
            committed[segment_id] += float(grant["reserved_exposure"])
        elif clip["status"] == "settled" and grant is not None and grant["settled_exposure"] is not None:
            committed[segment_id] += float(grant["settled_exposure"])
    for segment_id, total in committed.items():
        plans[segment_id].committed_exposure = total

    pending: dict[str, ClipPlan] = {}
    for clip in clips:
        if clip["status"] != "pending" or clip["segment_id"] not in plans:
            continue
        rate = None
        if curve is not None:
            try:
                rate = curve.mean_luminance(float(clip["angle_start_deg"]), float(clip["angle_end_deg"]))
            except CurveError:
                rate = None
        pending[clip["id"]] = ClipPlan(
            clip_id=clip["id"],
            clip_no=int(clip["clip_no"]),
            label=clip["label"],
            segment_id=clip["segment_id"],
            start_deg=float(clip["angle_start_deg"]),
            end_deg=float(clip["angle_end_deg"]),
            original_duration_s=float(clip["original_duration_s"]),
            floor_duration_s=float(clip["floor_duration_s"]),
            rate=rate,
        )
        plans[clip["segment_id"]].pending.append(pending[clip["id"]])

    for plan in plans.values():
        plan.pending.sort(key=lambda clip: clip.clip_no)
        if not plan.pending:
            plan.ratio = 1.0
            continue
        if any(clip.rate is None for clip in plan.pending):
            plan.ratio = None
            continue
        need = sum(clip.rate * clip.original_duration_s for clip in plan.pending)
        available = plan.available_exposure
        ratio = 1.0 if need <= available + EPSILON or need <= 0 else available / need
        plan.ratio = min(max(ratio, 0.0), 1.0)
        for clip in plan.pending:
            clip.planned_duration_s = clip.original_duration_s * plan.ratio
            clip.planned_exposure = clip.rate * clip.planned_duration_s

    reasons: list[dict] = []
    if curve is None:
        reasons.append({"code": "curve_missing", "detail": "Approve a calibration run before claiming clips."})
    else:
        off_curve = [clip for plan in plans.values() for clip in plan.pending if clip.rate is None]
        reasons.extend(
            {
                "code": "range_off_curve", "clip_no": clip.clip_no, "label": clip.label,
                "detail": "The clip range is not covered by the current spline.",
            }
            for clip in off_curve
        )
        below = [clip for plan in plans.values() for clip in plan.pending if clip.below_floor]
        reasons.extend(
            {
                "code": "below_floor", "clip_no": clip.clip_no, "label": clip.label,
                "planned_duration_s": round(clip.planned_duration_s, 6),
                "floor_duration_s": round(clip.floor_duration_s, 6),
            }
            for clip in below
        )

    return Budget(curve=curve, segments=plans, pending=pending, reasons=reasons)
