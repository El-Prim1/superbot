-- Migration 002_convene_state: Convene ownership and group references.

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM convene_state state
        LEFT JOIN groups ON groups.group_id = state.chat_id
        WHERE groups.group_id IS NULL
    ) THEN
        RAISE EXCEPTION
            'Cannot add convene_state.groups FK: orphan chat_id rows exist';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM convene_cooldown cooldown
        LEFT JOIN groups ON groups.group_id = cooldown.chat_id
        WHERE groups.group_id IS NULL
    ) THEN
        RAISE EXCEPTION
            'Cannot add convene_cooldown.groups FK: orphan chat_id rows exist';
    END IF;
END;
$$;

ALTER TABLE convene_state
    ADD COLUMN run_id TEXT,
    ADD COLUMN updated_at BIGINT;

UPDATE convene_state
SET run_id = md5(random()::text || clock_timestamp()::text || chat_id::text),
    updated_at = started_at
WHERE run_id IS NULL OR updated_at IS NULL;

ALTER TABLE convene_state
    ALTER COLUMN run_id SET NOT NULL,
    ALTER COLUMN updated_at SET NOT NULL,
    ALTER COLUMN active SET DEFAULT FALSE,
    ALTER COLUMN run_id SET DEFAULT md5(random()::text || clock_timestamp()::text),
    ALTER COLUMN updated_at SET DEFAULT 0;

ALTER TABLE convene_state
    ADD CONSTRAINT convene_state_groups_fk
    FOREIGN KEY (chat_id) REFERENCES groups(group_id);

ALTER TABLE convene_cooldown
    ADD CONSTRAINT convene_cooldown_groups_fk
    FOREIGN KEY (chat_id) REFERENCES groups(group_id);
