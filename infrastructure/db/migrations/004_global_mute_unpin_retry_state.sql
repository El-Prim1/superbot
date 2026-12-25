ALTER TABLE global_mute_unpin_operations
    ADD COLUMN attempt_count INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN last_error TEXT NULL,
    ADD COLUMN failed_at BIGINT NULL;

ALTER TABLE global_mute_unpin_operations
    DROP CONSTRAINT global_mute_unpin_operations_status_ck,
    ADD CONSTRAINT global_mute_unpin_operations_status_ck
        CHECK (status IN ('pending', 'processing', 'failed')),
    ADD CONSTRAINT global_mute_unpin_attempt_count_ck
        CHECK (attempt_count >= 0),
    ADD CONSTRAINT global_mute_unpin_failure_state_ck
        CHECK (
            (status = 'failed' AND failed_at IS NOT NULL AND last_error IS NOT NULL)
            OR (status <> 'failed' AND failed_at IS NULL)
        );
