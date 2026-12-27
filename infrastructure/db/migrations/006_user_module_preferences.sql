CREATE TABLE user_module_preferences (
    user_id       BIGINT PRIMARY KEY,
    active_module TEXT NOT NULL,
    CONSTRAINT user_module_preferences_active_module_check
        CHECK (active_module IN ('zovbot', 'mafia'))
);
