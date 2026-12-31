-- Esquema independiente de Yuri (mismo contenido que yuri_bot/database.py)
CREATE TABLE IF NOT EXISTS yumi_user_stats (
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

CREATE TABLE IF NOT EXISTS yumi_user_profiles (
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    bio TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '#409CFF',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS yumi_level_rewards (
    guild_id BIGINT NOT NULL,
    level INTEGER NOT NULL CHECK (level >= 1),
    role_id BIGINT NOT NULL,
    announce BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (guild_id, level)
);

CREATE TABLE IF NOT EXISTS yumi_excluded_channels (
    guild_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    PRIMARY KEY (guild_id, channel_id)
);

CREATE TABLE IF NOT EXISTS yumi_voice_config (
    guild_id BIGINT PRIMARY KEY,
    creator_channel_id BIGINT,
    category_id BIGINT,
    default_name TEXT NOT NULL DEFAULT 'Sala de {owner}',
    default_limit SMALLINT NOT NULL DEFAULT 0 CHECK (default_limit BETWEEN 0 AND 99),
    default_privacy TEXT NOT NULL DEFAULT 'public' CHECK (default_privacy IN ('public', 'private', 'allowlist')),
    panel_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    welcome_channel_id BIGINT,
    farewell_channel_id BIGINT,
    welcome_mode TEXT NOT NULL DEFAULT 'embed',
    welcome_title TEXT NOT NULL DEFAULT 'Bienvenido, {user}',
    welcome_message TEXT NOT NULL DEFAULT 'Llegaste a **{server}**. Pásale, entra a **Crear sala** si quieres tu sala de voz y usa `/nivel` para ver tu progreso.',
    welcome_image_url TEXT NOT NULL DEFAULT '',
    welcome_color TEXT NOT NULL DEFAULT '#E91E63',
    farewell_mode TEXT NOT NULL DEFAULT 'embed',
    farewell_title TEXT NOT NULL DEFAULT 'Adiós, {user}',
    farewell_message TEXT NOT NULL DEFAULT 'Esperamos verte de nuevo pronto.',
    farewell_image_url TEXT NOT NULL DEFAULT '',
    farewell_color TEXT NOT NULL DEFAULT '#5865F2',
    levelup_channel_id BIGINT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS yumi_boost_config (
    guild_id BIGINT PRIMARY KEY, enabled BOOLEAN NOT NULL DEFAULT FALSE, channel_id BIGINT,
    mode TEXT NOT NULL DEFAULT 'embed' CHECK (mode IN ('embed', 'text')),
    title TEXT NOT NULL DEFAULT '¡Gracias por impulsar {server}!',
    message TEXT NOT NULL DEFAULT '¡Gracias {user} por impulsar **{server}**!',
    image_url TEXT NOT NULL DEFAULT '', thumbnail_url TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '#F47FFF',
    footer TEXT NOT NULL DEFAULT 'Boosts del servidor: {boost_count}',
    timestamp BOOLEAN NOT NULL DEFAULT TRUE, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS yumi_module_config (
    guild_id BIGINT NOT NULL,
    module TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, module)
);

CREATE TABLE IF NOT EXISTS yumi_level_config (
    guild_id BIGINT PRIMARY KEY,
    messages_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    voice_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    message_xp_min INTEGER NOT NULL DEFAULT 15 CHECK (message_xp_min BETWEEN 0 AND 10000),
    message_xp_max INTEGER NOT NULL DEFAULT 25 CHECK (message_xp_max BETWEEN 0 AND 10000),
    message_cooldown INTEGER NOT NULL DEFAULT 60 CHECK (message_cooldown BETWEEN 0 AND 86400),
    voice_xp_min INTEGER NOT NULL DEFAULT 10 CHECK (voice_xp_min BETWEEN 0 AND 10000),
    voice_xp_max INTEGER NOT NULL DEFAULT 20 CHECK (voice_xp_max BETWEEN 0 AND 10000),
    voice_interval INTEGER NOT NULL DEFAULT 60 CHECK (voice_interval BETWEEN 10 AND 86400),
    min_message_length INTEGER NOT NULL DEFAULT 3 CHECK (min_message_length BETWEEN 0 AND 1000),
    no_solo_voice BOOLEAN NOT NULL DEFAULT TRUE,
    ignore_deafened BOOLEAN NOT NULL DEFAULT TRUE,
    levelup_message TEXT NOT NULL DEFAULT '✨ {user} subió al nivel **{level}**.',
    mention_user BOOLEAN NOT NULL DEFAULT TRUE,
    stack_rewards BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS yumi_temp_rooms (
    guild_id BIGINT NOT NULL,
    channel_id BIGINT PRIMARY KEY,
    owner_id BIGINT NOT NULL,
    creator_channel_id BIGINT NOT NULL,
    panel_message_id BIGINT,
    privacy TEXT NOT NULL DEFAULT 'public' CHECK (privacy IN ('public', 'private', 'allowlist')),
    waiting_room BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE yumi_temp_rooms ADD COLUMN IF NOT EXISTS waiting_room BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_yumi_temp_rooms_guild ON yumi_temp_rooms (guild_id);
CREATE INDEX IF NOT EXISTS idx_yumi_temp_rooms_owner ON yumi_temp_rooms (guild_id, owner_id);

CREATE TABLE IF NOT EXISTS yumi_user_room_names (
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    room_name TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, user_id)
);


CREATE TABLE IF NOT EXISTS yumi_streak_rewards (guild_id BIGINT, days INTEGER CHECK (days >= 1), role_id BIGINT, xp INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (guild_id, days));
CREATE TABLE IF NOT EXISTS yumi_streak_claims (guild_id BIGINT, user_id BIGINT, days INTEGER, PRIMARY KEY (guild_id, user_id, days));
CREATE TABLE IF NOT EXISTS yumi_weekly_config (guild_id BIGINT PRIMARY KEY, enabled BOOLEAN NOT NULL DEFAULT FALSE, channel_id BIGINT, role_id BIGINT, last_week DATE, winner_id BIGINT);
CREATE TABLE IF NOT EXISTS yumi_weekly_xp (guild_id BIGINT, user_id BIGINT, week DATE, xp BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (guild_id, week, user_id));
CREATE TABLE IF NOT EXISTS yumi_achievements (id BIGSERIAL PRIMARY KEY, guild_id BIGINT NOT NULL, name TEXT NOT NULL, metric TEXT NOT NULL, goal BIGINT NOT NULL CHECK (goal >= 1), role_id BIGINT);
CREATE TABLE IF NOT EXISTS yumi_user_achievements (guild_id BIGINT, user_id BIGINT, achievement_id BIGINT REFERENCES yumi_achievements(id) ON DELETE CASCADE, PRIMARY KEY (guild_id, user_id, achievement_id));

ALTER TABLE yumi_voice_config ADD COLUMN IF NOT EXISTS farewell_mode TEXT NOT NULL DEFAULT 'embed';
ALTER TABLE yumi_voice_config ADD COLUMN IF NOT EXISTS farewell_title TEXT NOT NULL DEFAULT 'Adiós, {user}';
ALTER TABLE yumi_voice_config ADD COLUMN IF NOT EXISTS farewell_message TEXT NOT NULL DEFAULT 'Esperamos verte de nuevo pronto.';
ALTER TABLE yumi_voice_config ADD COLUMN IF NOT EXISTS farewell_image_url TEXT NOT NULL DEFAULT '';
ALTER TABLE yumi_voice_config ADD COLUMN IF NOT EXISTS farewell_color TEXT NOT NULL DEFAULT '#5865F2';

CREATE TABLE IF NOT EXISTS yumi_temp_room_allowlist (
    guild_id BIGINT NOT NULL, channel_id BIGINT NOT NULL, user_id BIGINT NOT NULL,
    added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (channel_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_yumi_allowlist_guild ON yumi_temp_room_allowlist (guild_id);
