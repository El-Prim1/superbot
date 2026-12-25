-- Track every unfinished pin removal independently from the user's current pin.
-- There are deliberately no cascading deletes: an operation must survive until
-- its Telegram unpin has completed or the message is confirmed absent.

CREATE TABLE global_mute_unpin_operations (
    operation_id    TEXT PRIMARY KEY,
    user_id         BIGINT NOT NULL,
    chat_id         BIGINT NOT NULL,
    message_id      BIGINT NOT NULL,
    muted_until     BIGINT NOT NULL,
    next_attempt_at BIGINT NOT NULL,
    created_at      BIGINT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    processing_at   BIGINT NULL,
    CONSTRAINT global_mute_unpin_operations_status_ck
        CHECK (status IN ('pending', 'processing'))
);

ALTER TABLE global_mute_pins
    ADD COLUMN operation_id TEXT;

INSERT INTO global_mute_unpin_operations (
    operation_id,
    user_id,
    chat_id,
    message_id,
    muted_until,
    next_attempt_at,
    created_at,
    status,
    processing_at
)
SELECT
    'legacy:' || user_id::TEXT,
    user_id,
    chat_id,
    message_id,
    muted_until,
    muted_until,
    muted_until,
    'pending',
    NULL
FROM global_mute_pins;

UPDATE global_mute_pins
SET operation_id = 'legacy:' || user_id::TEXT
WHERE operation_id IS NULL;

ALTER TABLE global_mute_pins
    ALTER COLUMN operation_id SET NOT NULL;

CREATE INDEX global_mute_unpin_operations_user_idx
    ON global_mute_unpin_operations (user_id);

CREATE INDEX global_mute_unpin_operations_pending_idx
    ON global_mute_unpin_operations (next_attempt_at)
    WHERE status = 'pending';

CREATE INDEX global_mute_unpin_operations_processing_idx
    ON global_mute_unpin_operations (processing_at)
    WHERE status = 'processing';

CREATE INDEX global_mute_pins_operation_idx
    ON global_mute_pins (operation_id);
