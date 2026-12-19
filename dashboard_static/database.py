"""Persistencia PostgreSQL/Neon para Abo, con migración conservadora de SQLite."""
from __future__ import annotations

import asyncio
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg


_SCHEMA = """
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


CREATE TABLE IF NOT EXISTS autorole_panels (
    id BIGSERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    name TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT 'Haz clic en un botón para obtener o quitar un rol.',
    color INTEGER NOT NULL DEFAULT 5793266,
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
ALTER TABLE autorole_panels ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_autorole_panels_guild ON autorole_panels (guild_id);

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
CREATE INDEX IF NOT EXISTS idx_autorole_buttons_panel ON autorole_buttons (panel_id, position);


CREATE TABLE IF NOT EXISTS schema_migrations (
    migration_key TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


class Database:
    def __init__(self) -> None:
        self.pool: asyncpg.Pool | None = None

    @staticmethod
    def _normalize_dsn(dsn: str) -> str:
        """Keep Neon TLS requirements and discard libpq-only channel binding options."""
        parsed = urlsplit(dsn)
        query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
                 if key.lower() != "channel_binding"]
        if not any(key.lower() == "sslmode" for key, _ in query):
            query.append(("sslmode", "require"))
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment))

    async def connect(self) -> None:
        if self.pool is not None:
            return
        dsn = os.getenv("DATABASE_URL")
        if not dsn:
            raise RuntimeError(
                "Falta DATABASE_URL. Configura la cadena de conexión PostgreSQL de Neon "
                "como secreto/variable de entorno del servicio."
            )
        self.pool = await asyncpg.create_pool(
            dsn=self._normalize_dsn(dsn),
            ssl="require",
            min_size=1,
            max_size=8,
            command_timeout=30,
            statement_cache_size=0,
            server_settings={"application_name": "abo-discord-bot"},
        )
        async with self.pool.acquire() as connection:
            await connection.execute(_SCHEMA)
        await self.migrate_sqlite_if_present()

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()
            self.pool = None

    def _pool(self) -> asyncpg.Pool:
        if self.pool is None:
            raise RuntimeError("La base de datos no está conectada; inicializa Neon al iniciar el bot.")
        return self.pool

    async def execute(self, query: str, *args):
        async with self._pool().acquire() as connection:
            return await connection.execute(query, *args)

    async def fetch(self, query: str, *args):
        async with self._pool().acquire() as connection:
            return await connection.fetch(query, *args)

    async def fetchrow(self, query: str, *args):
        async with self._pool().acquire() as connection:
            return await connection.fetchrow(query, *args)

    async def fetchval(self, query: str, *args):
        async with self._pool().acquire() as connection:
            return await connection.fetchval(query, *args)

    async def set_setting(self, guild_id: int, key: str, value: str) -> None:
        await self.execute(
            """INSERT INTO guild_settings (guild_id, setting_key, setting_value)
               VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, setting_key) DO UPDATE
               SET setting_value = EXCLUDED.setting_value, updated_at = NOW()""",
            guild_id, key, value,
        )

    async def set_settings(self, guild_id: int, values: dict[str, str]) -> None:
        if not values:
            return
        async with self._pool().acquire() as connection:
            async with connection.transaction():
                await connection.executemany(
                    """INSERT INTO guild_settings (guild_id, setting_key, setting_value)
                       VALUES ($1, $2, $3)
                       ON CONFLICT (guild_id, setting_key) DO UPDATE
                       SET setting_value = EXCLUDED.setting_value, updated_at = NOW()""",
                    [(guild_id, key, value) for key, value in values.items()],
                )

    async def get_setting(self, guild_id: int, key: str, default: str | None = None) -> str | None:
        value = await self.fetchval(
            "SELECT setting_value FROM guild_settings WHERE guild_id = $1 AND setting_key = $2",
            guild_id, key,
        )
        return default if value is None else value

    async def get_settings(self, guild_id: int) -> dict[str, str]:
        rows = await self.fetch(
            "SELECT setting_key, setting_value FROM guild_settings WHERE guild_id = $1",
            guild_id,
        )
        return {row["setting_key"]: row["setting_value"] for row in rows}

    async def cleanup_activity(self, retention_days: int = 1, batch_size: int = 10000, max_per_table: int = 50000) -> dict[str, int]:
        """Elimina actividad histórica en lotes para mantener acotado Neon.

        El dashboard solo consulta actividad reciente, por lo que conservar más
        tiempo aumenta el tamaño de la base sin aportar datos visibles.
        """
        retention_days = max(1, min(int(retention_days), 31))
        batch_size = max(1000, min(int(batch_size), 10000))
        max_per_table = max(batch_size, min(int(max_per_table), 50000))
        deleted = {}
        for table in ("message_events", "member_joins"):
            total = 0
            while total < max_per_table:
                rows = await self.fetch(
                    f"""WITH doomed AS (
                           SELECT id FROM {table}
                           WHERE created_at < NOW() - ($1 * INTERVAL '1 day')
                           ORDER BY id LIMIT $2
                       )
                       DELETE FROM {table} t
                       USING doomed d
                       WHERE t.id = d.id
                       RETURNING t.id""",
                    retention_days, batch_size,
                )
                count = len(rows)
                total += count
                if count < batch_size:
                    break
            deleted[table] = total
        return deleted

    async def save_purge_scan(self, guild_id: int, candidate_user_ids: list[int]) -> None:
        await self.execute(
            """INSERT INTO purge_scans (guild_id, candidate_user_ids, scanned_at)
               VALUES ($1, $2, NOW())
               ON CONFLICT (guild_id) DO UPDATE
               SET candidate_user_ids = EXCLUDED.candidate_user_ids, scanned_at = NOW()""",
            guild_id, candidate_user_ids,
        )

    async def get_purge_scan(self, guild_id: int) -> list[int]:
        rows = await self.fetchval(
            "SELECT candidate_user_ids FROM purge_scans WHERE guild_id = $1",
            guild_id,
        )
        return list(rows or [])

    async def get_purge_scan_record(self, guild_id: int):
        row = await self.fetchrow(
            "SELECT candidate_user_ids, scanned_at FROM purge_scans WHERE guild_id = $1",
            guild_id,
        )
        return (list(row["candidate_user_ids"] or []), row["scanned_at"]) if row else None

    async def migrate_sqlite_if_present(self, path: str = "abo_memoria.db") -> None:
        """Import the old local database once; never delete or modify its source file."""
        source = Path(path)
        if not source.is_file():
            return
        marker = "sqlite_abo_memoria_v1"
        if await self.fetchval("SELECT 1 FROM schema_migrations WHERE migration_key = $1", marker):
            return

        payload = await asyncio.to_thread(self._read_sqlite, source)
        async with self._pool().acquire() as connection:
            async with connection.transaction():
                await connection.execute(
                    "SELECT pg_advisory_xact_lock(hashtext($1)::bigint)", marker,
                )
                if await connection.fetchval(
                    "SELECT 1 FROM schema_migrations WHERE migration_key = $1", marker,
                ):
                    return
                if payload["memoria"]:
                    await connection.executemany(
                        """INSERT INTO memory (user_id, channel_id, role, content, created_at)
                           VALUES ($1, $2, $3, $4, $5)""",
                        payload["memoria"],
                    )
                if payload["warns"]:
                    await connection.executemany(
                        """INSERT INTO warns (id, guild_id, user_id, moderator_id, reason, created_at)
                           VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (id) DO NOTHING""",
                        payload["warns"],
                    )
                    await connection.execute(
                        """SELECT setval(pg_get_serial_sequence('warns', 'id'),
                           GREATEST((SELECT COALESCE(MAX(id), 1) FROM warns), 1), TRUE)"""
                    )
                if payload["purge_exceptions"]:
                    await connection.executemany(
                        """INSERT INTO purge_exceptions (guild_id, user_id, razon, added_by, created_at)
                           VALUES ($1, $2, $3, $4, $5)
                           ON CONFLICT (guild_id, user_id) DO UPDATE
                           SET razon = EXCLUDED.razon, added_by = EXCLUDED.added_by,
                               created_at = EXCLUDED.created_at""",
                        payload["purge_exceptions"],
                    )
                await connection.execute(
                    "INSERT INTO schema_migrations (migration_key) VALUES ($1) ON CONFLICT DO NOTHING",
                    marker,
                )

    @staticmethod
    def _read_sqlite(path: Path) -> dict[str, list]:
        connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            tables = {row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )}

            def timestamp(value):
                if not value:
                    return datetime.now(timezone.utc)
                try:
                    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                except ValueError:
                    return datetime.now(timezone.utc)
                return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed

            result = {"memoria": [], "warns": [], "purge_exceptions": []}
            if "memoria" in tables:
                for row in connection.execute("SELECT user_id, canal_id, rol, contenido, timestamp FROM memoria"):
                    result["memoria"].append((row["user_id"], row["canal_id"], row["rol"], row["contenido"], timestamp(row["timestamp"])))
            if "warns" in tables:
                for row in connection.execute("SELECT id, guild_id, user_id, moderator_id, reason, timestamp FROM warns"):
                    result["warns"].append((row["id"], row["guild_id"], row["user_id"], row["moderator_id"], row["reason"], timestamp(row["timestamp"])))
            if "purga_exceptions" in tables:
                for row in connection.execute("SELECT guild_id, user_id, razon, added_by, timestamp FROM purga_exceptions"):
                    result["purge_exceptions"].append((row["guild_id"], row["user_id"], row["razon"], row["added_by"], timestamp(row["timestamp"])))
            return result
        finally:
            connection.close()


db = Database()
