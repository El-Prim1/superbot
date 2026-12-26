ALTER TABLE groups
    ADD COLUMN departed_at BIGINT NULL;

CREATE INDEX groups_departed_at_idx
    ON groups (departed_at)
    WHERE departed_at IS NOT NULL;
