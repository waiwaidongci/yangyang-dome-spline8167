CREATE INDEX exposure_clips_segment ON exposure_clips (segment_id, status, clip_no);
CREATE INDEX exposure_clips_pending ON exposure_clips (clip_no) WHERE status = 'pending';
CREATE INDEX exposure_grants_claim ON exposure_grants (claim_id, clip_id);
CREATE INDEX exposure_grants_open ON exposure_grants (clip_id) WHERE settled_at IS NULL;
CREATE INDEX exposure_curves_recent ON exposure_curves (version DESC);
