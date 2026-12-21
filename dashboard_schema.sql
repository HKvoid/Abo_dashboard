CREATE TABLE IF NOT EXISTS memory (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL DEFAULT 0,
    user_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE memory ADD COLUMN IF NOT EXISTS guild_id BIGINT NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS idx_memory_guild_user_channel_created
    ON memory (guild_id, user_id, channel_id, created_at DESC);

CREATE TABLE IF NOT EXISTS message_events (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    channel_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE message_events ADD COLUMN IF NOT EXISTS channel_id BIGINT;
CREATE INDEX IF NOT EXISTS idx_message_events_guild_created
    ON message_events (guild_id, created_at);
CREATE INDEX IF NOT EXISTS idx_message_events_created
    ON message_events (created_at);

CREATE TABLE IF NOT EXISTS statistics_excluded_channels (
    guild_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, channel_id)
);
CREATE INDEX IF NOT EXISTS idx_statistics_excluded_channels_guild
    ON statistics_excluded_channels (guild_id);

CREATE TABLE IF NOT EXISTS member_joins (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_member_joins_guild_created
    ON member_joins (guild_id, created_at);
CREATE INDEX IF NOT EXISTS idx_member_joins_created
    ON member_joins (created_at);

CREATE TABLE IF NOT EXISTS warns (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    moderator_id BIGINT NOT NULL,
    reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_warns_guild_user_created
    ON warns (guild_id, user_id, created_at);


CREATE TABLE IF NOT EXISTS purge_exceptions (
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    razon TEXT NOT NULL,
    added_by BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS purge_scans (
    guild_id BIGINT PRIMARY KEY,
    candidate_user_ids BIGINT[] NOT NULL DEFAULT ARRAY[]::BIGINT[],
    scanned_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id BIGINT NOT NULL,
    setting_key TEXT NOT NULL,
    setting_value TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, setting_key)
);

CREATE TABLE IF NOT EXISTS question_settings (
    guild_id BIGINT PRIMARY KEY,
    channel_id BIGINT,
    question_hour SMALLINT NOT NULL DEFAULT 12 CHECK (question_hour BETWEEN 0 AND 23),
    results_hour SMALLINT NOT NULL DEFAULT 20 CHECK (results_hour BETWEEN 0 AND 23),
    frequency_days INTEGER NOT NULL DEFAULT 1 CHECK (frequency_days BETWEEN 1 AND 365),
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    test_requested BOOLEAN NOT NULL DEFAULT FALSE,
    publish_requested BOOLEAN NOT NULL DEFAULT FALSE,
    results_requested BOOLEAN NOT NULL DEFAULT FALSE,
    image_url_1 TEXT NOT NULL DEFAULT '',
    image_url_2 TEXT NOT NULL DEFAULT '',
    image_url_3 TEXT NOT NULL DEFAULT '',
    last_question_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE question_settings ADD COLUMN IF NOT EXISTS test_requested BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE question_settings ADD COLUMN IF NOT EXISTS publish_requested BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE question_settings ADD COLUMN IF NOT EXISTS results_requested BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE question_settings ADD COLUMN IF NOT EXISTS image_url_1 TEXT NOT NULL DEFAULT '';
ALTER TABLE question_settings ADD COLUMN IF NOT EXISTS image_url_2 TEXT NOT NULL DEFAULT '';
ALTER TABLE question_settings ADD COLUMN IF NOT EXISTS image_url_3 TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS questions (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    prompt TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    results_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'published')),
    question_message_id BIGINT,
    results_message_id BIGINT
);
CREATE INDEX IF NOT EXISTS idx_questions_guild_status_results
    ON questions (guild_id, status, results_at);

CREATE TABLE IF NOT EXISTS question_answers (
    id BIGSERIAL PRIMARY KEY,
    question_id BIGINT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    answer TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (question_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_question_answers_question
    ON question_answers (question_id, created_at);

CREATE TABLE IF NOT EXISTS moty_settings (
    guild_id BIGINT PRIMARY KEY,
    channel_id BIGINT,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    nomination_start TIMESTAMPTZ,
    nomination_end TIMESTAMPTZ,
    voting_start TIMESTAMPTZ,
    voting_end TIMESTAMPTZ,
    nomination_duration_hours INTEGER NOT NULL DEFAULT 72,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE moty_settings ADD COLUMN IF NOT EXISTS nomination_duration_hours INTEGER NOT NULL DEFAULT 72;
ALTER TABLE moty_settings ADD COLUMN IF NOT EXISTS candidate_limit INTEGER NOT NULL DEFAULT 5;
ALTER TABLE moty_settings ADD COLUMN IF NOT EXISTS min_nominations INTEGER NOT NULL DEFAULT 2;

CREATE TABLE IF NOT EXISTS moty_events (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    nomination_start TIMESTAMPTZ NOT NULL,
    nomination_end TIMESTAMPTZ NOT NULL,
    voting_start TIMESTAMPTZ NOT NULL,
    voting_end TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'nominations' CHECK (status IN ('nominations','between','voting','finished')),
    nomination_message_id BIGINT,
    luck_message_id BIGINT,
    voting_message_id BIGINT,
    result_message_id BIGINT,
    nomination_messages TEXT NOT NULL DEFAULT '',
    voting_messages TEXT NOT NULL DEFAULT '',
    is_test BOOLEAN NOT NULL DEFAULT FALSE,
    cancelled BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (guild_id, nomination_start)
);
ALTER TABLE moty_events ADD COLUMN IF NOT EXISTS nomination_messages TEXT NOT NULL DEFAULT '';
ALTER TABLE moty_events ADD COLUMN IF NOT EXISTS voting_messages TEXT NOT NULL DEFAULT '';
ALTER TABLE moty_events ADD COLUMN IF NOT EXISTS result_message_id BIGINT;
ALTER TABLE moty_events ADD COLUMN IF NOT EXISTS is_test BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE moty_events ADD COLUMN IF NOT EXISTS cancelled BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE moty_events ADD COLUMN IF NOT EXISTS panel_refresh_requested BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_moty_events_guild_status ON moty_events (guild_id, status, nomination_end, voting_start, voting_end);

CREATE TABLE IF NOT EXISTS moty_nominations (
    id BIGSERIAL PRIMARY KEY,
    event_id BIGINT NOT NULL REFERENCES moty_events(id) ON DELETE CASCADE,
    guild_id BIGINT NOT NULL,
    nominator_id BIGINT NOT NULL,
    nominee_id BIGINT NOT NULL,
    category TEXT NOT NULL DEFAULT 'mejor_miembro',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- MOTY por categorías: una nominación por persona y categoría.
ALTER TABLE moty_nominations ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT 'mejor_miembro';
ALTER TABLE moty_nominations DROP CONSTRAINT IF EXISTS moty_nominations_event_id_nominator_id_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_moty_nominations_event_cat_nominator ON moty_nominations (event_id, category, nominator_id);
CREATE INDEX IF NOT EXISTS idx_moty_nominations_event_nominee ON moty_nominations (event_id, category, nominee_id);

CREATE TABLE IF NOT EXISTS moty_candidates (
    id BIGSERIAL PRIMARY KEY,
    event_id BIGINT NOT NULL REFERENCES moty_events(id) ON DELETE CASCADE,
    nominee_id BIGINT NOT NULL,
    nomination_count INTEGER NOT NULL DEFAULT 0,
    rank SMALLINT NOT NULL,
    category TEXT NOT NULL DEFAULT 'mejor_miembro'
);
-- MOTY por categorías: top 3 por categoría.
ALTER TABLE moty_candidates ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT 'mejor_miembro';
ALTER TABLE moty_candidates DROP CONSTRAINT IF EXISTS moty_candidates_event_id_nominee_id_key;
ALTER TABLE moty_candidates DROP CONSTRAINT IF EXISTS moty_candidates_event_id_rank_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_moty_candidates_event_cat_nominee ON moty_candidates (event_id, category, nominee_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_moty_candidates_event_cat_rank ON moty_candidates (event_id, category, rank);

CREATE TABLE IF NOT EXISTS moty_votes (
    id BIGSERIAL PRIMARY KEY,
    event_id BIGINT NOT NULL REFERENCES moty_events(id) ON DELETE CASCADE,
    guild_id BIGINT NOT NULL,
    voter_id BIGINT NOT NULL,
    candidate_id BIGINT NOT NULL REFERENCES moty_candidates(id) ON DELETE CASCADE,
    category TEXT NOT NULL DEFAULT 'mejor_miembro',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- MOTY por categorías: un voto por persona y categoría.
ALTER TABLE moty_votes ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT 'mejor_miembro';
ALTER TABLE moty_votes DROP CONSTRAINT IF EXISTS moty_votes_event_id_voter_id_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_moty_votes_event_cat_voter ON moty_votes (event_id, category, voter_id);
CREATE INDEX IF NOT EXISTS idx_moty_votes_candidate ON moty_votes (event_id, candidate_id);

-- Tag Role usa guild_settings con la clave tag_role_role_id.

CREATE TABLE IF NOT EXISTS bot_status (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    version TEXT NOT NULL DEFAULT '2.0',
    online BOOLEAN NOT NULL DEFAULT FALSE,
    guild_count INTEGER NOT NULL DEFAULT 0,
    user_count BIGINT NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ,
    last_seen TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS tickets (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL UNIQUE,
    opener_id BIGINT NOT NULL,
    title TEXT NOT NULL,
    details TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    claimed_by BIGINT,
    closed_by BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at TIMESTAMPTZ,
    transcript_message_id BIGINT,
    transcript_url TEXT,
    transcript_html BYTEA  -- legado; ya no se generan transcripciones
);
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS transcript_html BYTEA;
CREATE INDEX IF NOT EXISTS idx_tickets_guild_opener_status
    ON tickets (guild_id, opener_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_one_open_per_user
    ON tickets (guild_id, opener_id) WHERE status = 'open';

CREATE TABLE IF NOT EXISTS ticket_panels (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    name TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    image_url TEXT NOT NULL DEFAULT '',
    buttons TEXT NOT NULL DEFAULT '[{"emoji":"🎫","label":"Crear ticket"}]',
    channel_id BIGINT,
    message_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (guild_id, name)
);
ALTER TABLE ticket_panels ADD COLUMN IF NOT EXISTS image_url TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_ticket_panels_guild ON ticket_panels (guild_id, updated_at DESC);


CREATE TABLE IF NOT EXISTS schema_migrations (
    migration_key TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS autorole_panels (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    name TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT 'Haz clic en un botón para obtener o quitar un rol.',
    color INTEGER NOT NULL DEFAULT 11927039,
    image_url TEXT NOT NULL DEFAULT '',
    single_choice BOOLEAN NOT NULL DEFAULT FALSE,
    required_role_id BIGINT,
    channel_id BIGINT,
    message_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (guild_id, name)
);
ALTER TABLE autorole_panels ADD COLUMN IF NOT EXISTS single_choice BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE autorole_panels ADD COLUMN IF NOT EXISTS required_role_id BIGINT;
CREATE TABLE IF NOT EXISTS autorole_buttons (
    id BIGSERIAL PRIMARY KEY,
    panel_id BIGINT NOT NULL REFERENCES autorole_panels(id) ON DELETE CASCADE,
    guild_id BIGINT NOT NULL,
    role_id BIGINT NOT NULL,
    label TEXT NOT NULL,
    emoji TEXT NOT NULL DEFAULT '',
    style TEXT NOT NULL DEFAULT 'secondary',
    position INTEGER NOT NULL DEFAULT 0
);
ALTER TABLE autorole_panels ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_autorole_panels_guild ON autorole_panels (guild_id);
CREATE INDEX IF NOT EXISTS idx_autorole_buttons_panel ON autorole_buttons (panel_id, position);
