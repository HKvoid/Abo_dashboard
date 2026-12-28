-- Esquema compartido con Rumi (mismo contenido que rumi_bot/database.py)
CREATE TABLE IF NOT EXISTS rumi_user_stats (
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    xp BIGINT NOT NULL DEFAULT 0,
    level INTEGER NOT NULL DEFAULT 0,
    message_xp BIGINT NOT NULL DEFAULT 0,
    voice_xp BIGINT NOT NULL DEFAULT 0,
    last_message_xp TIMESTAMPTZ,
    last_voice_xp TIMESTAMPTZ,
    last_active_date DATE,
    streak INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS rumi_level_rewards (
    guild_id BIGINT NOT NULL,
    level INTEGER NOT NULL CHECK (level >= 1),
    role_id BIGINT NOT NULL,
    announce BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (guild_id, level)
);

CREATE TABLE IF NOT EXISTS rumi_excluded_channels (
    guild_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    PRIMARY KEY (guild_id, channel_id)
);

CREATE TABLE IF NOT EXISTS rumi_voice_config (
    guild_id BIGINT PRIMARY KEY,
    creator_channel_id BIGINT,
    category_id BIGINT,
    default_name TEXT NOT NULL DEFAULT 'Sala de {owner}',
    default_limit SMALLINT NOT NULL DEFAULT 0 CHECK (default_limit BETWEEN 0 AND 99),
    default_privacy TEXT NOT NULL DEFAULT 'public' CHECK (default_privacy IN ('public', 'private', 'allowlist')),
    panel_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    welcome_channel_id BIGINT,
    farewell_channel_id BIGINT,
    sibling_channels BIGINT[] NOT NULL DEFAULT ARRAY[]::BIGINT[],
    sibling_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    levelup_channel_id BIGINT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS rumi_module_config (
    guild_id BIGINT NOT NULL,
    module TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, module)
);

CREATE TABLE IF NOT EXISTS rumi_temp_rooms (
    guild_id BIGINT NOT NULL,
    channel_id BIGINT PRIMARY KEY,
    owner_id BIGINT NOT NULL,
    creator_channel_id BIGINT NOT NULL,
    panel_message_id BIGINT,
    privacy TEXT NOT NULL DEFAULT 'public' CHECK (privacy IN ('public', 'private', 'allowlist')),
    waiting_room BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE rumi_temp_rooms ADD COLUMN IF NOT EXISTS waiting_room BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_rumi_temp_rooms_guild ON rumi_temp_rooms (guild_id);
CREATE INDEX IF NOT EXISTS idx_rumi_temp_rooms_owner ON rumi_temp_rooms (guild_id, owner_id);

CREATE TABLE IF NOT EXISTS rumi_user_room_names (
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    room_name TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS shared_bot_memory (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    scope TEXT NOT NULL CHECK (scope IN ('server', 'user', 'channel')),
    user_id BIGINT,
    channel_id BIGINT,
    memory_key TEXT NOT NULL,
    content TEXT NOT NULL,
    visibility TEXT NOT NULL DEFAULT 'public' CHECK (visibility IN ('public', 'private')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (guild_id, scope, user_id, channel_id, memory_key)
);

CREATE TABLE IF NOT EXISTS shared_bot_events (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    source_bot TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_by TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[]
);
CREATE INDEX IF NOT EXISTS idx_shared_bot_events_pending ON shared_bot_events (guild_id, created_at);
