CREATE TABLE IF NOT EXISTS group_user_autonomy (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (user_id, session)
);
