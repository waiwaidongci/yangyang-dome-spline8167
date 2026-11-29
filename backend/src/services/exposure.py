"""Exposure budget service: curves, segments, clips, claims and settling."""
from src.database import pool
from src.domain import exposure
from src.enums import Verdict
from src.errors import Problem
from src.models import audit, exposure as store, reviews, runs


def _curve_row(row) -> exposure.Curve:
    return exposure.build_curve(row["degree"], row["knots"], row["coefficients"], version=row["version"])


def _current_curve(conn) -> exposure.Curve | None:
    row = store.latest_curve(conn)
    return None if row is None else _curve_row(row)


def _budget(conn) -> exposure.Budget:
    return exposure.plan_budget(
        store.list_segments(conn), store.list_clips(conn), store.all_grants(conn), _current_curve(conn),
    )


def _curve_item(row) -> dict:
    return {
        "version": row["version"], "run_id": row["run_id"], "degree": row["degree"],
        "knots": row["knots"], "coefficients": row["coefficients"], "created_at": row["created_at"],
    }


def _grant_item(grant, clips) -> dict:
    clip = clips[grant["clip_id"]]
    return {
        "clip_id": grant["clip_id"], "clip_no": clip["clip_no"], "label": clip["label"],
        "claim_id": grant["claim_id"],
        "curve": {
            "version": grant["curve_version"], "degree": grant["degree"],
            "knots": grant["knots"], "coefficients": grant["coefficients"],
        },
        "granted_duration_s": round(grant["granted_duration_s"], 6),
        "reserved_exposure_cd_s_m2": round(grant["reserved_exposure"], 6),
        "actual_duration_s": None if grant["actual_duration_s"] is None else round(grant["actual_duration_s"], 6),
        "settled_exposure_cd_s_m2": None if grant["settled_exposure"] is None else round(grant["settled_exposure"], 6),
        "claimed_at": grant["claimed_at"],
        "settled_at": grant["settled_at"],
    }


def _clips_by_id(conn):
    return {clip["id"]: clip for clip in store.list_clips(conn)}


# -- curves ---------------------------------------------------------------

def register_curve(run_id, actor_id):
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (exposure.BUDGET_LOCK,))
        run = runs.retrieve(conn, run_id)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        review = reviews.retrieve(conn, run_id)
        if review is None or review["verdict"] != Verdict.APPROVE:
            raise Problem(409, "curve_not_approved", "Only an approved run can supply a curve version.")
        existing = conn.execute(
            "SELECT version, run_id, degree, knots, coefficients, created_at FROM exposure_curves WHERE run_id=%s",
            (run_id,),
        ).fetchone()
        if existing is not None:
            return _curve_item(existing)
        diagnostics = run["report"]["diagnostics"]
        try:
            curve = exposure.build_curve(
                diagnostics["degree"], diagnostics["knots"], diagnostics["spline_coefficients"],
            )
            curve.mean_luminance(*exposure.DOMAIN)
        except (KeyError, exposure.CurveError, TypeError) as error:
            raise Problem(422, "curve_invalid", str(error)) from None
        row, created = store.insert_curve(
            conn, run_id, curve.degree, curve.knots.tolist(), curve.coefficients.tolist(),
        )
        if created:
            audit.record(conn, actor_id, "exposure.curve_published", row["version"], {"run_id": str(run_id)})
        return _curve_item(row)


def list_curves(limit, offset):
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT version, run_id, degree, knots, coefficients, created_at "
            "FROM exposure_curves ORDER BY version DESC LIMIT %s OFFSET %s", (limit, offset),
        ).fetchall()
    return [_curve_item(row) for row in rows]


# -- segments -------------------------------------------------------------

def list_segments():
    with pool.connection() as conn:
        rows = store.list_segments(conn)
    return [
        {
            "segment_id": row["id"], "start_deg": row["start_deg"], "end_deg": row["end_deg"],
            "cap_exposure_cd_s_m2": row["cap_exposure"], "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        for row in rows
    ]


def upsert_segment(segment_id, data, actor_id):
    if not data.start_deg < data.end_deg:
        raise Problem(422, "segment_range_invalid", "Segment start must be below its end.")
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (exposure.BUDGET_LOCK,))
        row = store.upsert_segment(conn, segment_id, data.start_deg, data.end_deg, data.cap_exposure_cd_s_m2)
        audit.record(conn, actor_id, "exposure.segment_defined", segment_id,
                     {"cap_exposure_cd_s_m2": data.cap_exposure_cd_s_m2})
    return {
        "segment_id": row["id"], "start_deg": row["start_deg"], "end_deg": row["end_deg"],
        "cap_exposure_cd_s_m2": row["cap_exposure"], "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


# -- clips ----------------------------------------------------------------

def _clip_item(clip) -> dict:
    return {
        "clip_id": clip["id"], "clip_no": clip["clip_no"], "label": clip["label"],
        "segment_id": clip["segment_id"], "angle_start_deg": clip["angle_start_deg"],
        "angle_end_deg": clip["angle_end_deg"], "original_duration_s": clip["original_duration_s"],
        "floor_duration_s": clip["floor_duration_s"], "status": clip["status"],
        "created_at": clip["created_at"],
    }


def list_clips(status=None):
    with pool.connection() as conn:
        rows = store.list_clips(conn, status)
    return [_clip_item(row) for row in rows]


def create_clip(data, actor_id):
    if not data.angle_start_deg < data.angle_end_deg:
        raise Problem(422, "clip_range_invalid", "Clip start angle must be below its end angle.")
    if data.floor_duration_s > data.original_duration_s:
        raise Problem(422, "floor_above_original", "Floor duration cannot exceed the original duration.")
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (exposure.BUDGET_LOCK,))
        segment = store.segment_by_id(conn, data.segment_id)
        if segment is None:
            raise Problem(404, "segment_missing", "Angle segment was not found.")
        if not (segment["start_deg"] - exposure.EPSILON <= data.angle_start_deg
                and data.angle_end_deg <= segment["end_deg"] + exposure.EPSILON):
            raise Problem(422, "clip_outside_segment", "The clip range must stay inside its angle segment.")
        if store.clip_by_label(conn, data.label) is not None:
            raise Problem(409, "clip_label_conflict", "That clip label already exists.")
        clip = store.insert_clip(
            conn, data.label, data.segment_id, data.angle_start_deg, data.angle_end_deg,
            data.original_duration_s, data.floor_duration_s,
        )
        audit.record(conn, actor_id, "exposure.clip_created", clip["id"], {"label": clip["label"]})
    return _clip_item(clip)


def read_clip(clip_no):
    with pool.connection() as conn:
        clip = store.clip_by_no(conn, clip_no)
        if clip is None:
            raise Problem(404, "clip_missing", "Clip was not found.")
        grant = store.grant_by_clip(conn, clip["id"])
        budget = _budget(conn)
    plan = budget.pending.get(clip["id"])
    grant_item = None
    if grant is not None:
        grant_item = _grant_item(grant, {clip["id"]: clip})
    return {"clip": _clip_item(clip), "grant": grant_item,
            "current_plan": None if plan is None else plan.public()}


# -- budget ---------------------------------------------------------------

def budget():
    with pool.connection() as conn:
        plan = _budget(conn)
    return plan.summary()


# -- claims ---------------------------------------------------------------

def claim(data, actor_id, key):
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (exposure.BUDGET_LOCK,))
        prior = store.claim_by_key(conn, actor_id, key)
        if prior is not None:
            if prior["requested_count"] != data.count or prior["segment_id"] != data.segment_id:
                raise Problem(409, "request_key_conflict", "Use a different idempotency key for this claim.")
            grants = store.grants_for_claim(conn, prior["id"])
            clips = _clips_by_id(conn)
            return {
                "claim_id": prior["id"], "requested_count": prior["requested_count"],
                "created_at": prior["created_at"],
                "grants": [_grant_item(grant, clips) for grant in grants],
                "budget": _budget(conn).summary(),
            }

        plan = _budget(conn)
        if plan.curve is None:
            raise Problem(409, "claim_halted", "No approved curve is available for issuing clips.")
        if plan.halted:
            raise Problem(409, "claim_halted", "A pending clip would fall below its floor duration.")
        candidates = [
            clip for clip in plan.pending.values()
            if data.segment_id is None or clip.segment_id == data.segment_id
        ]
        candidates.sort(key=lambda clip: clip.clip_no)
        if not candidates:
            raise Problem(409, "no_pending_clips", "No pending clip matches this request.")
        selected = candidates[:data.count]

        record = store.insert_claim(conn, actor_id, key, data.count, data.segment_id)
        grants = []
        for clip in selected:
            segment = plan.segments[clip.segment_id]
            duration = clip.original_duration_s * segment.ratio
            reserved = clip.rate * duration
            grant = store.insert_grant(conn, record["id"], plan.curve, clip.clip_id, duration, reserved)
            store.mark_claimed(conn, clip.clip_id)
            grants.append(grant)
        audit.record(conn, actor_id, "exposure.claimed", str(record["id"]),
                     {"count": len(grants), "curve_version": plan.curve.version})
        clips = _clips_by_id(conn)
        return {
            "claim_id": record["id"], "requested_count": record["requested_count"],
            "created_at": record["created_at"],
            "grants": [_grant_item(grant, clips) for grant in grants],
            "budget": _budget(conn).summary(),
        }


# -- settlement -----------------------------------------------------------

def _grant_curve(grant) -> exposure.Curve:
    return exposure.build_curve(grant["degree"], grant["knots"], grant["coefficients"], version=grant["curve_version"])


def settle(data, actor_id):
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (exposure.BUDGET_LOCK,))
        clip = store.clip_by_no(conn, data.clip_no)
        if clip is None:
            raise Problem(404, "clip_missing", "Clip was not found.")
        grant = store.grant_by_clip(conn, clip["id"], lock=True)
        if grant is None:
            raise Problem(409, "clip_not_claimed", "Clip has not been issued to anyone.")
        if grant["settled_at"] is not None:
            if abs(grant["actual_duration_s"] - data.actual_duration_s) <= 1e-6:
                return {"grant": _grant_item(grant, {clip["id"]: clip}), "budget": _budget(conn).summary()}
            raise Problem(409, "receipt_conflict", "This clip already settled with a different play time.")
        if data.actual_duration_s > grant["granted_duration_s"] + 1e-6:
            raise Problem(409, "receipt_overrun", "Actual play time exceeds the issued duration.")
        curve = _grant_curve(grant)
        try:
            rate = curve.mean_luminance(float(clip["angle_start_deg"]), float(clip["angle_end_deg"]))
        except exposure.CurveError as error:
            raise Problem(422, "curve_invalid", str(error)) from None
        settled = rate * data.actual_duration_s
        updated = store.settle_grant(conn, clip["id"], data.actual_duration_s, settled)
        store.mark_settled(conn, clip["id"])
        audit.record(conn, actor_id, "exposure.settled", clip["id"],
                     {"clip_no": clip["clip_no"], "actual_duration_s": data.actual_duration_s})
        return {"grant": _grant_item(updated, {clip["id"]: clip}), "budget": _budget(conn).summary()}
