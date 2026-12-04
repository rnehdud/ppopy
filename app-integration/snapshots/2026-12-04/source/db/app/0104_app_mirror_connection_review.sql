-- New device authorization metadata only. No grants or runtime activation.
-- Apply to the selected environment only after checking its current schema.
CREATE TABLE service.app_mirror_pairing (
    device_code_digest bytea PRIMARY KEY CHECK (octet_length(device_code_digest)=32),
    user_code_digest bytea NOT NULL UNIQUE CHECK (octet_length(user_code_digest)=32),
    source_key text NOT NULL CHECK (source_key ~ '^[0-9a-f]{64}$'),
    device_id uuid NOT NULL UNIQUE,
    device_name text NOT NULL CHECK (char_length(device_name) BETWEEN 1 AND 40),
    verification_number text NOT NULL CHECK (verification_number ~ '^[0-9]{6}$'),
    state text NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PENDING','APPROVED','DENIED','CONSUMED')),
    participant_id uuid REFERENCES service.participant_session(participant_id) ON DELETE CASCADE,
    parent_token_digest bytea CHECK (octet_length(parent_token_digest)=32),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    last_poll_at timestamptz,
    CHECK (expires_at>created_at),
    CHECK ((participant_id IS NULL)=(parent_token_digest IS NULL)),
    CHECK (state NOT IN ('APPROVED','CONSUMED') OR participant_id IS NOT NULL)
);
CREATE INDEX app_mirror_pairing_source_created ON service.app_mirror_pairing(source_key,created_at);
CREATE INDEX app_mirror_pairing_expiry ON service.app_mirror_pairing(expires_at,created_at);
CREATE TABLE service.app_mirror_device (
    device_id uuid PRIMARY KEY,
    participant_id uuid NOT NULL REFERENCES service.participant_session(participant_id) ON DELETE CASCADE,
    parent_token_digest bytea NOT NULL CHECK (octet_length(parent_token_digest)=32),
    token_digest bytea NOT NULL UNIQUE CHECK (octet_length(token_digest)=32),
    device_name text NOT NULL CHECK (char_length(device_name) BETWEEN 1 AND 40),
    scopes text[] NOT NULL CHECK (scopes=ARRAY['routine:read','result:read']::text[]),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    CHECK (expires_at>created_at)
);
CREATE INDEX app_mirror_device_participant ON service.app_mirror_device(participant_id);
CREATE INDEX app_mirror_device_expiry ON service.app_mirror_device(expires_at);
REVOKE ALL ON service.app_mirror_pairing,service.app_mirror_device FROM PUBLIC;
