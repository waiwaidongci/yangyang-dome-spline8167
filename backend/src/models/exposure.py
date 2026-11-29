"""Queries and mutations for curve versions, segments, clips and grants."""
from uuid import uuid4

from psycopg.types.json import Jsonb


CLIP_SUMMARY = (
    "id, clip_no, label, segment_id, angle_start_deg, angle_end_deg, "
    "original_duration_s, floor_duration_s, status, created_at"
)
GRANT_SUMMARY = (
    "clip_id, claim_id, curve_version, degree, knots, coefficients, "
    "granted_duration_s, reserved_exposure, actual_duration_s, settled_exposure, "
    "claimed_at, settled_at"
)


# -- curves ---------------------------------------------------------------

def latest_curve(conn):
    return conn.execute(
        "SELECT version, run_id, degree, knots, coefficients, created_at "
        "FROM exposure_curves ORDER BY version DESC LIMIT 1"
    ).fetchone()


def curve_by_version(conn, version):
    return conn.execute(
        "SELECT version, run_id, degree, knots, coefficients, created_at "
        "FROM exposure_curves WHERE version=%s", (version,),
    ).fetchone()


def insert_curve(conn, run_id, degree, knots, coefficients):
    created = conn.execute(
        "INSERT INTO exposure_curves(run_id, degree, knots, coefficients) "
        "VALUES (%s,%s,%s,%s) ON CONFLICT(run_id) DO NOTHING "
        "RETURNING version, run_id, degree, knots, coefficients, created_at",
        (run_id, degree, Jsonb(list(knots)), Jsonb(list(coefficients))),
    ).fetchone()
    if created:
        return created, True
    return conn.execute(
        "SELECT version, run_id, degree, knots, coefficients, created_at "
        "FROM exposure_curves WHERE run_id=%s", (run_id,),
    ).fetchone(), False


# -- segments -------------------------------------------------------------

def list_segments(conn):
    return conn.execute(
        "SELECT id, start_deg, end_deg, cap_exposure, created_at, updated_at "
        "FROM angle_segments ORDER BY start_deg, id"
    ).fetchall()


def segment_by_id(conn, segment_id):
    return conn.execute(
        "SELECT id, start_deg, end_deg, cap_exposure FROM angle_segments WHERE id=%s",
        (segment_id,),
    ).fetchone()


def upsert_segment(conn, segment_id, start_deg, end_deg, cap_exposure):
    return conn.execute(
        """INSERT INTO angle_segments(id, start_deg, end_deg, cap_exposure)
        VALUES (%s,%s,%s,%s)
        ON CONFLICT(id) DO UPDATE SET start_deg=EXCLUDED.start_deg, end_deg=EXCLUDED.end_deg,
            cap_exposure=EXCLUDED.cap_exposure, updated_at=now()
        RETURNING id, start_deg, end_deg, cap_exposure, created_at, updated_at""",
        (segment_id, start_deg, end_deg, cap_exposure),
    ).fetchone()


# -- clips ----------------------------------------------------------------

def list_clips(conn, status=None):
    if status is None:
        return conn.execute(f"SELECT {CLIP_SUMMARY} FROM exposure_clips ORDER BY clip_no").fetchall()
    return conn.execute(
        f"SELECT {CLIP_SUMMARY} FROM exposure_clips WHERE status=%s ORDER BY clip_no", (status,),
    ).fetchall()


def clip_by_no(conn, clip_no):
    return conn.execute(
        f"SELECT {CLIP_SUMMARY} FROM exposure_clips WHERE clip_no=%s", (clip_no,),
    ).fetchone()


def clip_by_label(conn, label):
    return conn.execute(
        f"SELECT {CLIP_SUMMARY} FROM exposure_clips WHERE label=%s", (label,),
    ).fetchone()


def insert_clip(conn, label, segment_id, start_deg, end_deg, original_duration_s, floor_duration_s):
    return conn.execute(
        f"""INSERT INTO exposure_clips(id, label, segment_id, angle_start_deg, angle_end_deg,
            original_duration_s, floor_duration_s)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING {CLIP_SUMMARY}""",
        (uuid4(), label, segment_id, start_deg, end_deg, original_duration_s, floor_duration_s),
    ).fetchone()


def mark_claimed(conn, clip_id):
    conn.execute("UPDATE exposure_clips SET status='claimed' WHERE id=%s AND status='pending'", (clip_id,))


def mark_settled(conn, clip_id):
    conn.execute("UPDATE exposure_clips SET status='settled' WHERE id=%s AND status='claimed'", (clip_id,))


# -- claims ---------------------------------------------------------------

def claim_by_key(conn, actor_id, request_key):
    return conn.execute(
        "SELECT id, actor_id, request_key, requested_count, segment_id, created_at "
        "FROM exposure_claims WHERE actor_id=%s AND request_key=%s", (actor_id, request_key),
    ).fetchone()


def insert_claim(conn, actor_id, request_key, requested_count, segment_id):
    return conn.execute(
        "INSERT INTO exposure_claims(id, actor_id, request_key, requested_count, segment_id) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING id, actor_id, request_key, requested_count, segment_id, created_at",
        (uuid4(), actor_id, request_key, requested_count, segment_id),
    ).fetchone()


# -- grants ---------------------------------------------------------------

def all_grants(conn):
    rows = conn.execute(f"SELECT {GRANT_SUMMARY} FROM exposure_grants").fetchall()
    return {row["clip_id"]: row for row in rows}


def grants_for_claim(conn, claim_id):
    return conn.execute(
        f"SELECT {GRANT_SUMMARY} FROM exposure_grants WHERE claim_id=%s ORDER BY granted_duration_s",
        (claim_id,),
    ).fetchall()


def grant_by_clip(conn, clip_id, lock=False):
    statement = f"SELECT {GRANT_SUMMARY} FROM exposure_grants WHERE clip_id=%s" + (" FOR UPDATE" if lock else "")
    return conn.execute(statement, (clip_id,)).fetchone()


def insert_grant(conn, claim_id, curve, clip_id, granted_duration_s, reserved_exposure):
    return conn.execute(
        f"""INSERT INTO exposure_grants(clip_id, claim_id, curve_version, degree, knots, coefficients,
            granted_duration_s, reserved_exposure)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {GRANT_SUMMARY}""",
        (clip_id, claim_id, curve.version, curve.degree, Jsonb(curve.knots.tolist()),
         Jsonb(curve.coefficients.tolist()), granted_duration_s, reserved_exposure),
    ).fetchone()


def settle_grant(conn, clip_id, actual_duration_s, settled_exposure):
    return conn.execute(
        f"""UPDATE exposure_grants SET actual_duration_s=%s, settled_exposure=%s, settled_at=now()
        WHERE clip_id=%s AND settled_at IS NULL RETURNING {GRANT_SUMMARY}""",
        (actual_duration_s, settled_exposure, clip_id),
    ).fetchone()
