-- Exposure budget for the planetarium show.
--
-- Every approved calibration run becomes an immutable curve version. Clips are
-- planned against the newest version, while claimed clips keep the curve and
-- duration that were issued to them. Exposures are expressed as
-- `cd*s/m^2` (mean luminance over the swept range multiplied by play time).

CREATE TABLE exposure_curves (
    version bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL UNIQUE REFERENCES runs(id),
    degree integer NOT NULL CHECK (degree >= 1),
    knots jsonb NOT NULL CHECK (jsonb_typeof(knots) = 'array'),
    coefficients jsonb NOT NULL CHECK (jsonb_typeof(coefficients) = 'array'),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE angle_segments (
    id text PRIMARY KEY,
    start_deg double precision NOT NULL,
    end_deg double precision NOT NULL,
    cap_exposure double precision NOT NULL CHECK (cap_exposure >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (start_deg >= 0 AND end_deg <= 88 AND start_deg < end_deg)
);

CREATE TABLE exposure_clips (
    id uuid PRIMARY KEY,
    clip_no bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    label text NOT NULL UNIQUE,
    segment_id text NOT NULL REFERENCES angle_segments(id),
    angle_start_deg double precision NOT NULL,
    angle_end_deg double precision NOT NULL,
    original_duration_s double precision NOT NULL CHECK (original_duration_s > 0),
    floor_duration_s double precision NOT NULL CHECK (floor_duration_s > 0),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','claimed','settled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (angle_start_deg >= 0 AND angle_end_deg <= 88 AND angle_start_deg < angle_end_deg),
    CHECK (floor_duration_s <= original_duration_s)
);

CREATE TABLE exposure_claims (
    id uuid PRIMARY KEY,
    actor_id uuid NOT NULL REFERENCES users(id),
    request_key text,
    requested_count integer NOT NULL CHECK (requested_count >= 1),
    segment_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (actor_id, request_key)
);

CREATE TABLE exposure_grants (
    clip_id uuid PRIMARY KEY REFERENCES exposure_clips(id),
    claim_id uuid NOT NULL REFERENCES exposure_claims(id),
    curve_version bigint NOT NULL REFERENCES exposure_curves(version),
    degree integer NOT NULL,
    knots jsonb NOT NULL,
    coefficients jsonb NOT NULL,
    granted_duration_s double precision NOT NULL CHECK (granted_duration_s >= 0),
    reserved_exposure double precision NOT NULL CHECK (reserved_exposure >= 0),
    actual_duration_s double precision CHECK (actual_duration_s >= 0),
    settled_exposure double precision CHECK (settled_exposure >= 0),
    claimed_at timestamptz NOT NULL DEFAULT now(),
    settled_at timestamptz,
    CHECK ((settled_at IS NULL) = (actual_duration_s IS NULL)),
    CHECK ((settled_at IS NULL) = (settled_exposure IS NULL)),
    CHECK (actual_duration_s IS NULL OR actual_duration_s <= granted_duration_s + 1e-6)
);
