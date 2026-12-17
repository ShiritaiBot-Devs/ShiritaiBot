-- Actor identity is independent of a private delivery channel. QQ official
-- member IDs are scoped to an individual group, even within the same app.
CREATE TABLE IF NOT EXISTS user_pointers (
    binding TEXT NOT NULL,
    scope TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id),
    nickname TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'auto',
    last_seen INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (binding,scope,actor_id)
);
CREATE INDEX IF NOT EXISTS idx_user_pointers_user ON user_pointers(user_id);

CREATE TABLE IF NOT EXISTS identity_group_activity (
    session TEXT NOT NULL,
    binding TEXT NOT NULL,
    scope TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    last_seen INTEGER NOT NULL,
    PRIMARY KEY (session,binding,scope,actor_id)
);
CREATE INDEX IF NOT EXISTS idx_identity_group_activity ON identity_group_activity(session,last_seen);

CREATE TABLE IF NOT EXISTS identity_link_codes (
    code TEXT PRIMARY KEY,
    user_id TEXT NOT NULL UNIQUE REFERENCES users(id),
    created_by TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS identity_link_attempts (
    user_id TEXT PRIMARY KEY,
    attempts INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS identity_link_requests (
    channel_ref TEXT PRIMARY KEY,
    target_uid TEXT NOT NULL UNIQUE REFERENCES users(id),
    source_uid TEXT NOT NULL UNIQUE REFERENCES users(id),
    receipt TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);

-- Backfill existing private endpoints. The resolver folds any duplicate
-- OneBot accounts on their next access, including directory sync at startup.
INSERT OR IGNORE INTO user_pointers(binding,scope,actor_id,user_id,nickname,source,last_seen)
    SELECT CASE platform WHEN 'onebot11' THEN 'onebot11'
        WHEN 'feishu' THEN 'feishu.' || substr(channel_ref,length(adapter_id)+10,
            instr(channel_ref,'/')-length(adapter_id)-10)
        WHEN 'qq_official' THEN substr(channel_ref,length(adapter_id)+10,
            instr(channel_ref,'/')-length(adapter_id)-10) END,
        CASE platform WHEN 'qq_official' THEN 'c2c' ELSE '*' END,
        platform_user_id,user_id,nickname_cache,
        CASE user_id WHEN 'owner' THEN 'owner_config' ELSE 'auto' END,last_seen
    FROM user_identities WHERE platform IN ('onebot11','feishu','qq_official')
    ORDER BY user_id<>'owner',last_seen DESC;

CREATE INDEX IF NOT EXISTS idx_turn_memory_scope
    ON records(json_extract(data,'$.memory_scope'), json_extract(data,'$.loop'), scope)
    WHERE kind='turn';

-- A browser-only installation has an owner even without a DM endpoint.
INSERT OR IGNORE INTO users(id,tier,created,updated) VALUES('owner','owner',unixepoch(),unixepoch());
INSERT OR IGNORE INTO user_pointers(binding,scope,actor_id,user_id,source)
    VALUES('web','*','owner','owner','owner_config');
