"""
dashboard.py — Web Service standalone para Railway.
El pool asyncpg se inicializa dentro del worker con before_request,
porque on_starting corre en el master y los workers no heredan el loop.
"""
import os
import asyncio
import threading
import io
import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse
import asyncpg
import aiohttp
from PIL import Image, UnidentifiedImageError

from flask import Flask, jsonify, request, send_from_directory, Response, redirect, session as flask_session, url_for
from functools import wraps
from dotenv import load_dotenv
from werkzeug.middleware.proxy_fix import ProxyFix

# Contrato compartido con el bot, mantenido como archivo independiente.
SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "dashboard_schema.sql")
with open(SCHEMA_PATH, encoding="utf-8") as schema_file:
    ABO_SCHEMA = schema_file.read()
YURI_SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "yuri_schema.sql")
with open(YURI_SCHEMA_PATH, encoding="utf-8") as schema_file:
    YURI_SCHEMA = schema_file.read()

load_dotenv()

DATABASE_URL     = os.getenv("DATABASE_URL", "")
DISCORD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "").strip()
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "").strip()
DISCORD_REDIRECT_URI = os.getenv("DISCORD_REDIRECT_URI", "").strip()
FLASK_SESSION_SECRET = os.getenv("FLASK_SESSION_SECRET", "").strip()
BOT_TOKEN        = (os.getenv("BOT_TOKEN") or os.getenv("DISCORD_TOKEN", "")).strip().strip('"\'')
if BOT_TOKEN.lower().startswith("bot "): BOT_TOKEN = BOT_TOKEN[4:].strip()
PORT             = int(os.getenv("PORT", "10000"))
if not (DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET and DISCORD_REDIRECT_URI and FLASK_SESSION_SECRET):
    raise RuntimeError("Configura las credenciales completas de Discord OAuth2 y FLASK_SESSION_SECRET")
MAX_IMAGE_BYTES  = 5 * 1024 * 1024

app = Flask(__name__, static_folder="dashboard_static", static_url_path="")
app.config["SECRET_KEY"] = FLASK_SESSION_SECRET
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.getenv("SESSION_COOKIE_SECURE", "true").lower() == "true"
# Sesión persistente: la cookie sobrevive al cerrar la pestaña/navegador y se renueva con el uso.
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=int(os.getenv("SESSION_DAYS", "30")))
app.config["SESSION_REFRESH_EACH_REQUEST"] = True
app.config["MAX_CONTENT_LENGTH"] = MAX_IMAGE_BYTES + 64 * 1024  # margen para multipart/form-data
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

_pool = None
_loop = None
_initialized = False
_init_lock = threading.Lock()


def _normalize_dsn(dsn):
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    p = urlsplit(dsn)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
         if k.lower() != "channel_binding"]
    if not any(k.lower() == "sslmode" for k, _ in q):
        q.append(("sslmode", "require"))
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), p.fragment))


def _run_loop(loop):
    asyncio.set_event_loop(loop)
    loop.run_forever()


def _ensure_initialized():
    """Inicializa el loop y el pool la primera vez que llega un request al worker."""
    global _pool, _loop, _initialized
    if _initialized:
        return
    with _init_lock:
        if _initialized:
            return
        loop = asyncio.new_event_loop()
        _loop = loop
        t = threading.Thread(target=_run_loop, args=(loop,), daemon=True)
        t.start()
        future = asyncio.run_coroutine_threadsafe(_init_pool_inner(), loop)
        future.result(timeout=20)
        _initialized = True
        print("[Abo Dashboard] Pool de Neon listo en worker ✅")


async def _init_pool_inner():
    global _pool
    if not DATABASE_URL:
        raise RuntimeError("Falta DATABASE_URL para iniciar el dashboard")
    _pool = await asyncpg.create_pool(
        dsn=_normalize_dsn(DATABASE_URL),
        ssl="require",
        min_size=0, max_size=2,
        command_timeout=20,
        statement_cache_size=0,
    )
    async with _pool.acquire() as connection:
        await connection.execute(ABO_SCHEMA)
        await connection.execute(YURI_SCHEMA)
        await connection.execute("""CREATE TABLE IF NOT EXISTS yumi_level_config (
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
        )""")
        await connection.execute("""ALTER TABLE yumi_voice_config
            ADD COLUMN IF NOT EXISTS creator_channel_id BIGINT,
            ADD COLUMN IF NOT EXISTS category_id BIGINT,
            ADD COLUMN IF NOT EXISTS default_name TEXT NOT NULL DEFAULT 'Sala de {owner}',
            ADD COLUMN IF NOT EXISTS default_limit SMALLINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS default_privacy TEXT NOT NULL DEFAULT 'public',
            ADD COLUMN IF NOT EXISTS panel_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            ADD COLUMN IF NOT EXISTS welcome_channel_id BIGINT,
            ADD COLUMN IF NOT EXISTS farewell_channel_id BIGINT,
            ADD COLUMN IF NOT EXISTS welcome_mode TEXT NOT NULL DEFAULT 'embed',
            ADD COLUMN IF NOT EXISTS welcome_title TEXT NOT NULL DEFAULT 'Bienvenido, {user}',
            ADD COLUMN IF NOT EXISTS welcome_message TEXT NOT NULL DEFAULT 'Llegaste a **{server}**. Pásale, entra a **Crear sala** si quieres tu sala de voz y usa `/nivel` para ver tu progreso.',
            ADD COLUMN IF NOT EXISTS welcome_image_url TEXT NOT NULL DEFAULT '',
            ADD COLUMN IF NOT EXISTS welcome_color TEXT NOT NULL DEFAULT '#E91E63',
            ADD COLUMN IF NOT EXISTS farewell_mode TEXT NOT NULL DEFAULT 'embed',
            ADD COLUMN IF NOT EXISTS farewell_title TEXT NOT NULL DEFAULT 'Adiós, {user}',
            ADD COLUMN IF NOT EXISTS farewell_message TEXT NOT NULL DEFAULT 'Esperamos verte de nuevo pronto.',
            ADD COLUMN IF NOT EXISTS farewell_image_url TEXT NOT NULL DEFAULT '',
            ADD COLUMN IF NOT EXISTS farewell_color TEXT NOT NULL DEFAULT '#5865F2',
            ADD COLUMN IF NOT EXISTS levelup_channel_id BIGINT,
            ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()""")
        await connection.execute("""CREATE TABLE IF NOT EXISTS bot_status (
            id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1), version TEXT NOT NULL DEFAULT '2.0',
            online BOOLEAN NOT NULL DEFAULT FALSE, guild_count INTEGER NOT NULL DEFAULT 0,
            user_count BIGINT NOT NULL DEFAULT 0, started_at TIMESTAMPTZ, last_seen TIMESTAMPTZ
        )""")
        await connection.execute("""CREATE TABLE IF NOT EXISTS dashboard_uploads (
            guild_id BIGINT NOT NULL, kind TEXT NOT NULL, mime_type TEXT NOT NULL,
            file_data BYTEA NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (guild_id, kind)
        )""")


@app.before_request
def before_request():
    if request.path != "/health":
        _ensure_initialized()

@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


def run_async(coro):
    return asyncio.run_coroutine_threadsafe(coro, _loop).result(timeout=15)


async def _fetch(q, *a):
    async with _pool.acquire() as c: return await c.fetch(q, *a)

async def _fetchrow(q, *a):
    async with _pool.acquire() as c: return await c.fetchrow(q, *a)

async def _fetchval(q, *a):
    async with _pool.acquire() as c: return await c.fetchval(q, *a)

async def _execute(q, *a):
    async with _pool.acquire() as c: return await c.execute(q, *a)


# ── Helpers ───────────────────────────────────────────────────────────────────
# Los IDs de Discord (64 bits) superan 2^53: JavaScript los redondea si viajan como
# número JSON. Se envían siempre como texto.
_ID_FIELDS = ("id", "guild_id", "user_id", "moderator_id", "opener_id", "claimed_by", "closed_by",
              "channel_id", "message_id", "added_by", "role_id", "required_role_id",
              "panel_id", "question_id", "event_id", "candidate_id", "nominee_id")


def _ids_as_str(d):
    for key in _ID_FIELDS:
        if d.get(key) is not None:
            d[key] = str(d[key])
    return d


_IMAGE_TYPES = {
    "image/png":  lambda b: b.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": lambda b: b.startswith(b"\xff\xd8\xff"),
    "image/gif":  lambda b: b.startswith((b"GIF87a", b"GIF89a")),
    "image/webp": lambda b: len(b) > 12 and b[:4] == b"RIFF" and b[8:12] == b"WEBP",
}


def _public_base_url():
    """Origen HTTPS público del dashboard, sin '/' final."""
    base = (os.getenv("PUBLIC_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    return base or request.host_url.rstrip("/")


# ── Discord OAuth2 ─────────────────────────────────────────────────────────────
DISCORD_API = "https://discord.com/api/v10"
PERM_ADMINISTRATOR = 0x8
PERM_MANAGE_GUILD = 0x20


def _oauth_enabled():
    return bool(DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET and DISCORD_REDIRECT_URI and FLASK_SESSION_SECRET)


async def _oauth_request(method, url, *, headers=None, data=None):
    request_headers = {"Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    async with aiohttp.ClientSession() as client:
        async with client.request(method, url, headers=request_headers, data=data) as response:
            body = await response.text()
            if response.status >= 300:
                detail = body[:500].replace("\n", " ").strip() or "respuesta vacía"
                raise RuntimeError(f"Discord OAuth devolvió {response.status}: {detail}")
            try:
                return json.loads(body)
            except (TypeError, json.JSONDecodeError) as error:
                detail = body[:300].replace("\n", " ").strip() or "respuesta vacía"
                raise RuntimeError(
                    f"Discord OAuth devolvió una respuesta no JSON: {detail}"
                ) from error


@app.get("/auth/discord")
def discord_login():
    if not _oauth_enabled():
        return jsonify({"error": "OAuth de Discord no está configurado"}), 503
    state = secrets.token_urlsafe(32)
    flask_session.permanent = True
    flask_session["oauth_state"] = state
    params = {"client_id": DISCORD_CLIENT_ID, "redirect_uri": DISCORD_REDIRECT_URI,
              "response_type": "code", "scope": "identify guilds", "state": state}
    return redirect("https://discord.com/oauth2/authorize?" + urlencode(params))


@app.get("/auth/callback")
def discord_callback():
    if not _oauth_enabled():
        return jsonify({"error": "OAuth de Discord no está configurado"}), 503
    if request.args.get("state") != flask_session.pop("oauth_state", None):
        return jsonify({"error": "Estado OAuth inválido"}), 400
    code = request.args.get("code", "")
    if not code:
        return jsonify({"error": "Discord no devolvió un código de autorización"}), 400
    try:
        token = run_async(_oauth_request("POST", f"{DISCORD_API}/oauth2/token", data={
            "client_id": DISCORD_CLIENT_ID, "client_secret": DISCORD_CLIENT_SECRET,
            "grant_type": "authorization_code", "code": code, "redirect_uri": DISCORD_REDIRECT_URI,
        }))
        access = token["access_token"]
        headers = {"Authorization": f"Bearer {access}"}
        user = run_async(_oauth_request("GET", f"{DISCORD_API}/users/@me", headers=headers))
        user_guilds = run_async(_oauth_request("GET", f"{DISCORD_API}/users/@me/guilds", headers=headers))
        bot_guilds = run_async(_oauth_request("GET", f"{DISCORD_API}/users/@me/guilds", headers={"Authorization": f"Bot {BOT_TOKEN}"})) if BOT_TOKEN else []
        bot_ids = {str(g.get("id")) for g in bot_guilds}
        allowed = []
        for guild in user_guilds:
            permissions = int(guild.get("permissions", 0))
            if str(guild.get("id")) in bot_ids and (guild.get("owner") or permissions & (PERM_ADMINISTRATOR | PERM_MANAGE_GUILD)):
                allowed.append({"id": str(guild["id"]), "name": guild.get("name", "Servidor"), "icon": guild.get("icon")})
        flask_session.permanent = True
        flask_session["discord_user"] = {"id": str(user.get("id")), "username": user.get("username", "Usuario"), "avatar": user.get("avatar")}
        flask_session["oauth_access_token"] = access
        flask_session["guilds_checked_at"] = time.time()
        flask_session["discord_guilds"] = allowed
        return redirect(url_for("serve_dashboard"))
    except (KeyError, RuntimeError, TypeError, ValueError) as error:
        app.logger.warning("OAuth Discord fallido: %s", error)
        return jsonify({"error": "No se pudo validar la cuenta de Discord"}), 502


@app.get("/auth/logout")
def discord_logout():
    flask_session.clear()
    return jsonify({"ok": True})


@app.get("/api/session")
def get_session():
    user = flask_session.get("discord_user")
    return jsonify({"authenticated": bool(user), "user": user})


@app.get("/api/discord/guilds")
def get_oauth_guilds():
    return jsonify({"guilds": flask_session.get("discord_guilds", [])})


# ── Auth ──────────────────────────────────────────────────────────────────────
def _refresh_session_guilds():
    access = flask_session.get("oauth_access_token")
    if not access or not BOT_TOKEN:
        return False
    user_guilds = run_async(_oauth_request("GET", f"{DISCORD_API}/users/@me/guilds", headers={"Authorization": f"Bearer {access}"}))
    bot_guilds = run_async(_oauth_request("GET", f"{DISCORD_API}/users/@me/guilds", headers={"Authorization": f"Bot {BOT_TOKEN}"}))
    bot_ids = {str(g.get("id")) for g in bot_guilds}
    allowed = []
    for guild in user_guilds:
        permissions = int(guild.get("permissions", 0))
        if str(guild.get("id")) in bot_ids and (guild.get("owner") or permissions & (PERM_ADMINISTRATOR | PERM_MANAGE_GUILD)):
            allowed.append({"id": str(guild["id"]), "name": guild.get("name", "Servidor"), "icon": guild.get("icon")})
    flask_session["discord_guilds"] = allowed
    flask_session["guilds_checked_at"] = time.time()
    return True

def require_auth(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user = flask_session.get("discord_user")
        if not user:
            return jsonify({"error": "Debes iniciar sesión con Discord"}), 401
        if time.time() - float(flask_session.get("guilds_checked_at", 0)) > 900:
            try:
                if not _refresh_session_guilds():
                    return jsonify({"error": "Sesión OAuth expirada; vuelve a iniciar sesión"}), 401
            except Exception:
                flask_session.clear()
                return jsonify({"error": "No se pudo revalidar tu sesión de Discord"}), 401
        requested_guild = kwargs.get("guild_id")
        if requested_guild is not None and str(requested_guild) not in {str(g["id"]) for g in flask_session.get("discord_guilds", [])}:
            return jsonify({"error": "No tienes permisos para este servidor"}), 403
        return f(*args, **kwargs)
    return decorated


# ── Settings ──────────────────────────────────────────────────────────────────
@app.get("/api/settings/<int:guild_id>")
@require_auth
def get_settings(guild_id):
    rows = run_async(_fetch(
        "SELECT setting_key, setting_value FROM guild_settings WHERE guild_id = $1",
        guild_id
    ))
    return jsonify({r["setting_key"]: r["setting_value"] for r in rows})


@app.post("/api/settings/<int:guild_id>")
@require_auth
def save_settings(guild_id):
    data = request.get_json(force=True) or {}
    if not isinstance(data, dict) or not data:
        return jsonify({"error": "Sin datos"}), 400
    allowed_keys = {"ticket_category_id", "ticket_staff_role_id", "ticket_log_channel_id",
                    "am_timeout_enabled", "am_ban_enabled", "am_timeout_warns", "am_ban_warns",
                    "roles_comandos", "scan_role_ids", "tag_role_role_id", "command_prefix",
                    "explotar_gif_url", "tocar_gif_url", "tocar_gif_url_1", "tocar_gif_url_2", "tocar_gif_url_3",
                    "tocar_gif_url_4", "tocar_gif_url_5", "tocar_gif_url_6",
                    "mute_gif_url", "warn_gif_url", "limpia_gif_url",
                    "ia_system_prompt", "ia_model", "ia_temperature", "ia_max_tokens", "ia_history_limit"}
    if any(key not in allowed_keys for key in data):
        return jsonify({"error": "Ajuste no permitido"}), 400
    if len(data.get("ia_system_prompt", "")) > 4000:
        return jsonify({"error": "El prompt es demasiado largo"}), 400
    if "command_prefix" in data:
        prefix = str(data["command_prefix"]).strip()
        if not re.fullmatch(r"(?:[A-Za-z]{1,4}|[^A-Za-z0-9\s])", prefix):
            return jsonify({"error": "El prefijo debe ser un símbolo o una palabra de 1 a 4 letras, sin espacios"}), 400
        data["command_prefix"] = prefix
    if "tag_role_role_id" in data:
        role_id = str(data["tag_role_role_id"]).strip()
        if not role_id.isdigit():
            return jsonify({"error": "El rol del Tag Role no es válido"}), 400
        try:
            valid_roles = run_async(_guild_assignable_role_ids(guild_id))
        except RuntimeError as error:
            return jsonify({"error": str(error)}), 502
        if role_id not in valid_roles:
            return jsonify({"error": "Ese rol no pertenece al servidor o es administrado"}), 400
        data["tag_role_role_id"] = role_id
    gif_keys = {"explotar_gif_url", "tocar_gif_url", "mute_gif_url", "warn_gif_url", "limpia_gif_url"}
    gif_keys |= {f"tocar_gif_url_{index}" for index in range(1, 7)}
    for gif_key in gif_keys & set(data):
        gif_url = str(data[gif_key]).strip()
        parsed = urlparse(gif_url)
        if gif_url and (parsed.scheme not in {"http", "https"} or not parsed.netloc or len(gif_url) > 1000):
            return jsonify({"error": "El GIF debe ser una URL http:// o https:// válida de máximo 1000 caracteres"}), 400
        data[gif_key] = gif_url

    async def _save():
        async with _pool.acquire() as conn:
            await conn.executemany(
                """INSERT INTO guild_settings (guild_id, setting_key, setting_value)
                   VALUES ($1, $2, $3)
                   ON CONFLICT (guild_id, setting_key) DO UPDATE
                   SET setting_value = EXCLUDED.setting_value, updated_at = NOW()""",
                [(guild_id, k, str(v)) for k, v in data.items()],
            )
    run_async(_save())
    return jsonify({"ok": True})


@app.post("/api/tag-role/<int:guild_id>/sync")
@require_auth
def request_tag_role_sync(guild_id):
    """Pide al bot una sincronización única sin exponer otro token al navegador."""
    run_async(_execute(
        """INSERT INTO guild_settings (guild_id, setting_key, setting_value)
           VALUES ($1, 'tag_role_sync_requested', '1')
           ON CONFLICT (guild_id, setting_key) DO UPDATE
           SET setting_value='1', updated_at=NOW()""",
        guild_id,
    ))
    return jsonify({"ok": True, "message": "Sincronización solicitada al bot"})


@app.delete("/api/settings/<int:guild_id>/<key>")
@require_auth
def delete_setting(guild_id, key):
    run_async(_execute(
        "DELETE FROM guild_settings WHERE guild_id = $1 AND setting_key = $2",
        guild_id, key
    ))
    return jsonify({"ok": True})



# ── Warns ─────────────────────────────────────────────────────────────────────
@app.get("/api/warns/<int:guild_id>")
@require_auth
def get_warns(guild_id):
    try:
        limit = max(1, min(int(request.args.get("limit", 50)), 200))
        offset = max(0, int(request.args.get("offset", 0)))
    except (TypeError, ValueError):
        return jsonify({"error": "limit u offset inválido"}), 400
    q      = request.args.get("q", "").strip()

    if q:
        rows = run_async(_fetch(
            """SELECT id, guild_id, user_id, moderator_id, reason,
                      created_at AT TIME ZONE 'UTC' AS created_at
               FROM warns WHERE guild_id = $1 AND (reason ILIKE $2 OR user_id::text = $3)
               ORDER BY created_at DESC LIMIT $4 OFFSET $5""",
            guild_id, f"%{q}%", q, limit, offset
        ))
    else:
        rows = run_async(_fetch(
            """SELECT id, guild_id, user_id, moderator_id, reason,
                      created_at AT TIME ZONE 'UTC' AS created_at
               FROM warns WHERE guild_id = $1
               ORDER BY created_at DESC LIMIT $2 OFFSET $3""",
            guild_id, limit, offset
        ))

    total = run_async(_fetchval("SELECT COUNT(*) FROM warns WHERE guild_id = $1", guild_id))

    def s(r):
        d = _ids_as_str(dict(r))
        d["created_at"] = d["created_at"].isoformat() if d.get("created_at") else None
        return d

    return jsonify({"warns": [s(r) for r in rows], "total": total})


@app.delete("/api/warns/<int:guild_id>/<int:warn_id>")
@require_auth
def delete_warn(guild_id, warn_id):
    run_async(_execute("DELETE FROM warns WHERE id = $1 AND guild_id = $2", warn_id, guild_id))
    return jsonify({"ok": True})


@app.delete("/api/warns/<int:guild_id>/user/<int:user_id>")
@require_auth
def delete_user_warns(guild_id, user_id):
    run_async(_execute(
        "DELETE FROM warns WHERE guild_id = $1 AND user_id = $2", guild_id, user_id
    ))
    return jsonify({"ok": True})


# ── Tickets ───────────────────────────────────────────────────────────────────
@app.get("/api/tickets/<int:guild_id>")
@require_auth
def get_tickets(guild_id):
    status = request.args.get("status", "")
    try:
        limit = max(1, min(int(request.args.get("limit", 50)), 200))
        offset = max(0, int(request.args.get("offset", 0)))
    except (TypeError, ValueError):
        return jsonify({"error": "limit u offset inválido"}), 400

    base = """SELECT id, channel_id, opener_id, title, details, status,
                     claimed_by, closed_by,
                     created_at AT TIME ZONE 'UTC' AS created_at,
                     closed_at  AT TIME ZONE 'UTC' AS closed_at
              FROM tickets WHERE guild_id = $1"""
    if status:
        rows = run_async(_fetch(
            base + " AND status=$2 ORDER BY created_at DESC LIMIT $3 OFFSET $4",
            guild_id, status, limit, offset
        ))
    else:
        rows = run_async(_fetch(
            base + " ORDER BY created_at DESC LIMIT $2 OFFSET $3",
            guild_id, limit, offset
        ))

    total = run_async(_fetchval("SELECT COUNT(*) FROM tickets WHERE guild_id=$1", guild_id))

    def s(r):
        d = _ids_as_str(dict(r))
        for k in ("created_at", "closed_at"):
            if d.get(k): d[k] = d[k].isoformat()
        return d

    return jsonify({"tickets": [s(r) for r in rows], "total": total})


@app.get("/api/tickets/<int:guild_id>/stats")
@require_auth
def ticket_stats(guild_id):
    row = run_async(_fetchrow(
        """SELECT COUNT(*) FILTER (WHERE status='open')   AS open_count,
                  COUNT(*) FILTER (WHERE status='open' AND claimed_by IS NOT NULL) AS claimed_count,
                  COUNT(*) FILTER (WHERE status='closed') AS closed_count,
                  COUNT(*)                                 AS total
           FROM tickets WHERE guild_id=$1""", guild_id
    ))
    return jsonify(dict(row))


# ── Excepciones purga ─────────────────────────────────────────────────────────
@app.get("/api/purge-exceptions/<int:guild_id>")
@require_auth
def get_purge_exceptions(guild_id):
    rows = run_async(_fetch(
        """SELECT user_id, razon, added_by,
                  created_at AT TIME ZONE 'UTC' AS created_at
           FROM purge_exceptions WHERE guild_id=$1 ORDER BY created_at DESC""",
        guild_id
    ))
    def s(r):
        d = _ids_as_str(dict(r))
        if d.get("created_at"): d["created_at"] = d["created_at"].isoformat()
        return d
    return jsonify({"exceptions": [s(r) for r in rows]})


@app.post("/api/purge-exceptions/<int:guild_id>")
@require_auth
def add_purge_exception(guild_id):
    body     = request.get_json(force=True) or {}
    user_id  = body.get("user_id")
    razon    = body.get("razon", "Agregado desde dashboard")
    added_by = (flask_session.get("discord_user") or {}).get("id")
    if not user_id or not str(user_id).isdigit() or not added_by or not str(added_by).isdigit():
        return jsonify({"error": "user_id inválido"}), 400
    run_async(_execute(
        """INSERT INTO purge_exceptions (guild_id, user_id, razon, added_by)
           VALUES ($1,$2,$3,$4)
           ON CONFLICT (guild_id, user_id) DO UPDATE
           SET razon=EXCLUDED.razon, added_by=EXCLUDED.added_by, created_at=NOW()""",
        guild_id, int(user_id), str(razon), int(added_by)
    ))
    return jsonify({"ok": True})


@app.delete("/api/purge-exceptions/<int:guild_id>/<int:user_id>")
@require_auth
def delete_purge_exception(guild_id, user_id):
    run_async(_execute(
        "DELETE FROM purge_exceptions WHERE guild_id=$1 AND user_id=$2",
        guild_id, user_id
    ))
    return jsonify({"ok": True})


# ── Paneles de tickets ────────────────────────────────────────────────────────
@app.get("/api/ticket-panels/<int:guild_id>")
@require_auth
def get_ticket_panels(guild_id):
    rows = run_async(_fetch(
        """SELECT id, name, title, description, image_url, buttons, channel_id, message_id,
                  created_at AT TIME ZONE 'UTC' AS created_at,
                  updated_at AT TIME ZONE 'UTC' AS updated_at
           FROM ticket_panels WHERE guild_id=$1 ORDER BY name""", guild_id
    ))
    result = []
    for row in rows:
        item = _ids_as_str(dict(row))
        try:
            item["buttons"] = json.loads(item["buttons"] or "[]")
        except (TypeError, json.JSONDecodeError):
            item["buttons"] = []
        for key in ("created_at", "updated_at"):
            if item.get(key): item[key] = item[key].isoformat()
        result.append(item)
    return jsonify({"panels": result})


def _panel_payload(body):
    name = str(body.get("name", "")).strip()[:80]
    title = str(body.get("title", "Ayuda y soporte")).strip()[:100]
    description = str(body.get("description", "Selecciona una opción para crear un ticket.")).strip()[:1000]
    image_url = str(body.get("image_url", "")).strip()[:1000]
    buttons = body.get("buttons", [])
    if not name:
        raise ValueError("El nombre del panel es obligatorio")
    if not isinstance(buttons, list) or not buttons:
        raise ValueError("Agrega al menos un botón")
    clean = []
    for item in buttons[:10]:
        if not isinstance(item, dict): continue
        label = str(item.get("label", "")).strip()[:40]
        if label:
            style = str(item.get("style", "secondary"))
            if style not in {"secondary", "success", "danger", "primary"}: style = "secondary"
            clean.append({"emoji": str(item.get("emoji", "🎫"))[:8] or "🎫", "label": label, "style": style})
    if not clean:
        raise ValueError("Agrega al menos un botón válido")
    if image_url and not image_url.startswith(("http://", "https://")):
        raise ValueError("La imagen debe ser una URL http:// o https://")
    return name, title or name, description, image_url, json.dumps(clean, ensure_ascii=False)


@app.post("/api/ticket-panels/<int:guild_id>")
@require_auth
def create_ticket_panel(guild_id):
    try:
        name, title, description, image_url, buttons = _panel_payload(request.get_json(force=True) or {})
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    try:
        row = run_async(_fetchrow(
            """INSERT INTO ticket_panels (guild_id, name, title, description, image_url, buttons)
               VALUES ($1,$2,$3,$4,$5,$6) RETURNING id""",
            guild_id, name, title, description, image_url, buttons,
        ))
    except asyncpg.UniqueViolationError:
        return jsonify({"error": "Ya existe un panel con ese nombre"}), 409
    return jsonify({"ok": True, "id": row["id"]}), 201


@app.put("/api/ticket-panels/<int:guild_id>/<int:panel_id>")
@require_auth
def update_ticket_panel(guild_id, panel_id):
    try:
        name, title, description, image_url, buttons = _panel_payload(request.get_json(force=True) or {})
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    try:
        status = run_async(_execute(
            """UPDATE ticket_panels SET name=$1, title=$2, description=$3, image_url=$4, buttons=$5,
                      updated_at=NOW() WHERE id=$6 AND guild_id=$7""",
            name, title, description, image_url, buttons, panel_id, guild_id,
        ))
    except asyncpg.UniqueViolationError:
        return jsonify({"error": "Ya existe un panel con ese nombre"}), 409
    if status.endswith("0"):
        return jsonify({"error": "Panel no encontrado"}), 404
    return jsonify({"ok": True})


@app.delete("/api/ticket-panels/<int:guild_id>/<int:panel_id>")
@require_auth
def delete_ticket_panel(guild_id, panel_id):
    async def _delete():
        async with _pool.acquire() as conn:
            async with conn.transaction():
                status = await conn.execute("DELETE FROM ticket_panels WHERE id=$1 AND guild_id=$2", panel_id, guild_id)
                await conn.execute("DELETE FROM dashboard_uploads WHERE guild_id=$1 AND kind=$2", guild_id, f"panel:{panel_id}")
                return status
    status = run_async(_delete())
    if status.endswith("0"):
        return jsonify({"error": "Panel no encontrado"}), 404
    return jsonify({"ok": True})

@app.post("/api/ticket-panels/<int:guild_id>/<int:panel_id>/image")
@require_auth
def upload_ticket_panel_image(guild_id, panel_id):
    panel = run_async(_fetchrow("SELECT id FROM ticket_panels WHERE id=$1 AND guild_id=$2", panel_id, guild_id))
    if not panel:
        return jsonify({"error": "Panel no encontrado"}), 404
    image = request.files.get("image")
    if not image or not image.filename:
        return jsonify({"error": "Selecciona una imagen"}), 400
    mime = (image.mimetype or "").lower()
    validator = _IMAGE_TYPES.get(mime)
    if not validator:
        return jsonify({"error": "Formato no compatible. Usa PNG, JPG, GIF o WebP"}), 415
    raw = image.stream.read(MAX_IMAGE_BYTES + 1)
    if not raw or len(raw) > MAX_IMAGE_BYTES or not validator(raw):
        return jsonify({"error": "La imagen no es válida o supera el límite de 5 MB"}), 415
    try:
        with Image.open(io.BytesIO(raw)) as decoded:
            expected = {"image/png":"PNG", "image/jpeg":"JPEG", "image/gif":"GIF", "image/webp":"WEBP"}[mime]
            if decoded.format != expected or decoded.width * decoded.height > 40_000_000: return jsonify({"error":"La imagen no es válida"}), 415
            decoded.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        return jsonify({"error": "No se pudo validar la imagen"}), 415
    kind = f"panel:{panel_id}"
    url = f"{_public_base_url()}/api/ticket-panels/{guild_id}/{panel_id}/image"
    async def _store():
        async with _pool.acquire() as conn:
            await conn.execute("""INSERT INTO dashboard_uploads (guild_id, kind, mime_type, file_data)
                VALUES ($1,$2,$3,$4) ON CONFLICT (guild_id, kind) DO UPDATE SET
                mime_type=EXCLUDED.mime_type, file_data=EXCLUDED.file_data, updated_at=NOW()""", guild_id, kind, mime, raw)
            await conn.execute("UPDATE ticket_panels SET image_url=$1, updated_at=NOW() WHERE id=$2 AND guild_id=$3", url, panel_id, guild_id)
    run_async(_store())
    return jsonify({"ok": True, "url": url, "size": len(raw)})


@app.get("/api/ticket-panels/<int:guild_id>/<int:panel_id>/image")
def get_ticket_panel_image(guild_id, panel_id):
    row = run_async(_fetchrow("SELECT mime_type, file_data FROM dashboard_uploads WHERE guild_id=$1 AND kind=$2", guild_id, f"panel:{panel_id}"))
    if not row: return jsonify({"error": "Imagen no encontrada"}), 404
    return Response(bytes(row["file_data"]), mimetype=row["mime_type"], headers={"Cache-Control":"public, max-age=3600", "X-Content-Type-Options":"nosniff"})


@app.delete("/api/ticket-panels/<int:guild_id>/<int:panel_id>/image")
@require_auth
def delete_ticket_panel_image(guild_id, panel_id):
    async def _delete():
        async with _pool.acquire() as conn:
            await conn.execute("DELETE FROM dashboard_uploads WHERE guild_id=$1 AND kind=$2", guild_id, f"panel:{panel_id}")
            await conn.execute("UPDATE ticket_panels SET image_url='', updated_at=NOW() WHERE id=$1 AND guild_id=$2", panel_id, guild_id)
    run_async(_delete())
    return jsonify({"ok": True})



# ── Publicación de paneles de tickets desde el dashboard ─────────────────────
def _discord_message_payload(panel, buttons):
    style_map = {"primary": 1, "secondary": 2, "success": 3, "danger": 4}
    children = [{"type": 10, "content": f"# {panel['title'][:256]}"}]
    if panel.get("description"):
        children.append({"type": 10, "content": panel["description"][:4096]})
    children.append({"type": 14, "divider": True, "spacing": 1})
    for i, button in enumerate(buttons[:10]):
        button_payload = {
            "type": 2,
            "style": style_map.get(button.get("style"), 2),
            "custom_id": f"abo:ticket:panel:{panel['id']}:button:{i}",
        }
        if button.get("emoji"):
            button_payload["emoji"] = {"name": button["emoji"]}
        else:
            button_payload["label"] = button["label"]
        children.append({
            "type": 9,
            "components": [{"type": 10, "content": f"**{button['label']}**\nPulsa el botón para abrir un ticket."}],
            "accessory": button_payload,
        })
    if panel.get("image_url", "").startswith(("http://", "https://")):
        children.append({"type": 12, "items": [{"media": {"url": panel["image_url"][:1000]}}]})
    return {
        "flags": 1 << 15,
        "components": [{"type": 17, "accent_color": 0xB5FDFF, "components": children}],
    }

async def _discord_request(method, url, payload=None):
    if not BOT_TOKEN:
        raise RuntimeError("Falta BOT_TOKEN")
    headers={"Authorization":f"Bot {BOT_TOKEN}", "Content-Type":"application/json"}
    async with aiohttp.ClientSession() as session:
        async with session.request(method, url, headers=headers, json=payload) as resp:
            text=await resp.text()
            if resp.status >= 300:
                raise RuntimeError(f"Discord devolvió {resp.status}: {text[:300]}")
            return json.loads(text) if text else {}

@app.post("/api/ticket-panels/<int:guild_id>/<int:panel_id>/publish")
@require_auth
def publish_ticket_panel(guild_id, panel_id):
    body=request.get_json(force=True) or {}; channel_id=str(body.get("channel_id", "")).strip()
    if not channel_id.isdigit(): return jsonify({"error":"channel_id inválido"}),400
    panel=run_async(_fetchrow("SELECT id,title,description,image_url,buttons,channel_id,message_id FROM ticket_panels WHERE id=$1 AND guild_id=$2",panel_id,guild_id))
    if not panel: return jsonify({"error":"Panel no encontrado"}),404
    try: buttons=json.loads(panel["buttons"] or "[]")
    except (TypeError,json.JSONDecodeError): buttons=[]
    try:
        channel = run_async(_discord_request("GET", f"https://discord.com/api/v10/channels/{channel_id}"))
        if str(channel.get("guild_id")) != str(guild_id):
            return jsonify({"error": "El canal no pertenece a este servidor"}), 400
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 502
    payload=_discord_message_payload(dict(panel), buttons[:10])
    try: message=run_async(_discord_request("POST",f"https://discord.com/api/v10/channels/{channel_id}/messages",payload))
    except RuntimeError as e: return jsonify({"error":str(e)}),502
    if panel["message_id"] and panel["channel_id"] and (str(panel["channel_id"])!=channel_id or str(panel["message_id"])!=str(message.get("id"))):
        try: run_async(_discord_request("DELETE",f"https://discord.com/api/v10/channels/{panel['channel_id']}/messages/{panel['message_id']}"))
        except RuntimeError: pass
    run_async(_execute("UPDATE ticket_panels SET channel_id=$1,message_id=$2,updated_at=NOW() WHERE id=$3 AND guild_id=$4",int(channel_id),int(message["id"]),panel_id,guild_id))
    return jsonify({"ok":True,"channel_id":channel_id,"message_id":str(message["id"])})

@app.post("/api/ticket-panels/<int:guild_id>/<int:panel_id>/sync")
@require_auth
def sync_ticket_panel(guild_id, panel_id):
    panel=run_async(_fetchrow("SELECT id,title,description,image_url,buttons,channel_id,message_id FROM ticket_panels WHERE id=$1 AND guild_id=$2",panel_id,guild_id))
    if not panel or not panel["channel_id"] or not panel["message_id"]: return jsonify({"error":"El panel aún no está publicado"}),400
    try: buttons=json.loads(panel["buttons"] or "[]")
    except (TypeError,json.JSONDecodeError): buttons=[]
    try: run_async(_discord_request("PATCH",f"https://discord.com/api/v10/channels/{panel['channel_id']}/messages/{panel['message_id']}",_discord_message_payload(dict(panel),buttons[:10])))
    except RuntimeError as e: return jsonify({"error":str(e)}),502
    return jsonify({"ok":True})

# ── Roles de Discord ───────────────────────────────────────────────────────────

@app.get("/api/roles/<int:guild_id>")
@require_auth
def get_guild_roles(guild_id):
    """Devuelve la lista de roles del servidor consultando la API de Discord."""
    if not BOT_TOKEN:
        return jsonify({"error": "Falta la variable BOT_TOKEN en Railway"}), 500

    async def _fetch_roles():
        headers = {"Authorization": f"Bot {BOT_TOKEN}"}
        url = f"https://discord.com/api/v10/guilds/{guild_id}/roles"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status != 200:
                    print(f"[Abo Dashboard] Discord roles {resp.status}: {(await resp.text())[:200]}", flush=True)
                    return None, resp.status
                data = await resp.json()
                return data, None

    roles, error = run_async(_fetch_roles())
    if error:
        return jsonify({"error": f"Discord devolvió {error}"}), 502
    if roles is None:
        return jsonify({"error": "No se pudieron cargar los roles"}), 502

    # Filtrar @everyone y roles de bots, ordenar por posición desc
    filtered = [
        {"id": r["id"], "name": r["name"], "color": r["color"], "position": r["position"]}
        for r in roles
        if r["name"] != "@everyone" and not r.get("managed", False)
    ]
    filtered.sort(key=lambda r: r["position"], reverse=True)
    return jsonify({"roles": filtered})


# ── Autoroles ─────────────────────────────────────────────────────────────────
async def _guild_assignable_role_ids(guild_id):
    roles = await _discord_request("GET", f"https://discord.com/api/v10/guilds/{guild_id}/roles")
    return {str(role["id"]) for role in roles if role.get("name") != "@everyone" and not role.get("managed", False)}

def _validate_role_ids(guild_id, role_ids):
    try:
        valid = run_async(_guild_assignable_role_ids(guild_id))
    except RuntimeError as error:
        return False, str(error)
    invalid = [str(role_id) for role_id in role_ids if str(role_id) not in valid]
    return (not invalid, "Los roles no pertenecen a este servidor o son administrados: " + ", ".join(invalid))


@app.get("/api/autoroles/<int:guild_id>")
@require_auth
def get_autorole_panels(guild_id):
    rows = run_async(_fetch(
        """SELECT id, name, title, description, color, image_url, single_choice, required_role_id, channel_id, message_id,
                  created_at AT TIME ZONE 'UTC' AS created_at,
                  updated_at AT TIME ZONE 'UTC' AS updated_at
           FROM autorole_panels WHERE guild_id=$1 ORDER BY id""", guild_id
    ))
    result = []
    for row in rows:
        item = dict(row)
        for key in ("created_at", "updated_at"):
            if item.get(key): item[key] = item[key].isoformat()
        # Cargar botones del panel
        buttons = run_async(_fetch(
            "SELECT id, role_id, label, emoji, style, position FROM autorole_buttons WHERE panel_id=$1 ORDER BY position",
            item["id"]
        ))
        # Los IDs de Discord (64 bits) se mandan como texto: JavaScript los redondea
        # si van como número y entonces el <select> de roles ya no encuentra el rol.
        item["buttons"] = [{**dict(b), "role_id": str(b["role_id"])} for b in buttons]
        for key in ("channel_id", "message_id", "required_role_id"):
            if item.get(key) is not None: item[key] = str(item[key])
        result.append(item)
    return jsonify({"panels": result})


@app.post("/api/autoroles/<int:guild_id>")
@require_auth
def create_autorole_panel(guild_id):
    body = request.get_json(force=True) or {}
    name = str(body.get("name", "")).strip()[:80]
    title = str(body.get("title", "")).strip()[:100]
    description = str(body.get("description", "Haz clic en un botón para obtener o quitar un rol.")).strip()[:1000]
    image_url = str(body.get("image_url", "")).strip()[:1000]
    single_choice = bool(body.get("single_choice", False))
    required_role_id = body.get("required_role_id") or None
    if required_role_id is not None:
        try:
            required_role_id = int(required_role_id)
        except (TypeError, ValueError):
            return jsonify({"error": "El rol requerido no es válido"}), 400
        ok, role_error = _validate_role_ids(guild_id, [required_role_id])
        if not ok:
            return jsonify({"error": role_error}), 400
    try:
        color = int(body.get("color", 11927039))
    except (TypeError, ValueError):
        return jsonify({"error": "color inválido"}), 400
    if not 0 <= color <= 0xFFFFFF:
        return jsonify({"error": "color fuera de rango"}), 400
    buttons = body.get("buttons", [])

    if not name:
        return jsonify({"error": "El nombre es obligatorio"}), 400
    if not title:
        return jsonify({"error": "El título es obligatorio"}), 400
    if image_url and not image_url.startswith(("http://", "https://")):
        return jsonify({"error": "La imagen debe ser una URL http(s)://"}), 400

    clean_buttons = []
    for btn in buttons[:25]:
        if not isinstance(btn, dict): continue
        label = str(btn.get("label", "")).strip()[:40]
        role_id = btn.get("role_id")
        if label and role_id:
            style = btn.get("style", "secondary")
            if style not in {"primary", "secondary", "success", "danger"}: style = "secondary"
            try:
                clean_buttons.append({
                    "role_id": int(role_id),
                    "label": label,
                    "emoji": str(btn.get("emoji", ""))[:8],
                    "style": style,
                })
            except (TypeError, ValueError):
                return jsonify({"error": "role_id inválido"}), 400

    ok, role_error = _validate_role_ids(guild_id, [item["role_id"] for item in clean_buttons])
    if not ok:
        return jsonify({"error": role_error}), 400

    async def _create():
        async with _pool.acquire() as conn:
            try:
                row = await conn.fetchrow(
                    """INSERT INTO autorole_panels (guild_id, name, title, description, color, image_url, single_choice, required_role_id)
                       VALUES ($1,$2,$3,$4,$5,$6,$7,$8) RETURNING id""",
                    guild_id, name, title, description, color, image_url, single_choice, required_role_id,
                )
            except asyncpg.UniqueViolationError:
                return None, "Ya existe un panel con ese nombre"
            panel_id = row["id"]
            for i, btn in enumerate(clean_buttons):
                await conn.execute(
                    """INSERT INTO autorole_buttons (panel_id, guild_id, role_id, label, emoji, style, position)
                       VALUES ($1,$2,$3,$4,$5,$6,$7)""",
                    panel_id, guild_id, btn["role_id"], btn["label"], btn["emoji"], btn["style"], i,
                )
            return panel_id, None

    panel_id, error = run_async(_create())
    if error:
        return jsonify({"error": error}), 409
    return jsonify({"ok": True, "id": panel_id}), 201


@app.put("/api/autoroles/<int:guild_id>/<int:panel_id>")
@require_auth
def update_autorole_panel(guild_id, panel_id):
    body = request.get_json(force=True) or {}
    name = str(body.get("name", "")).strip()[:80]
    title = str(body.get("title", "")).strip()[:100]
    description = str(body.get("description", "")).strip()[:1000]
    image_url = str(body.get("image_url", "")).strip()[:1000]
    single_choice = bool(body.get("single_choice", False))
    required_role_id = body.get("required_role_id") or None
    if required_role_id is not None:
        try:
            required_role_id = int(required_role_id)
        except (TypeError, ValueError):
            return jsonify({"error": "El rol requerido no es válido"}), 400
        ok, role_error = _validate_role_ids(guild_id, [required_role_id])
        if not ok:
            return jsonify({"error": role_error}), 400
    try:
        color = int(body.get("color", 11927039))
    except (TypeError, ValueError):
        return jsonify({"error": "color inválido"}), 400
    if not 0 <= color <= 0xFFFFFF:
        return jsonify({"error": "color fuera de rango"}), 400
    # Si un cliente antiguo o una petición parcial no manda botones, conservar
    # los existentes. El dashboard actual sí manda la lista completa.
    buttons_supplied = "buttons" in body
    buttons = body.get("buttons", [])

    if not name or not title:
        return jsonify({"error": "Nombre y título son obligatorios"}), 400
    if image_url and not image_url.startswith(("http://", "https://")):
        return jsonify({"error": "La imagen debe ser una URL http(s)://"}), 400

    clean_buttons = []
    if buttons_supplied:
        for btn in buttons[:25]:
            if not isinstance(btn, dict): continue
            label = str(btn.get("label", "")).strip()[:40]
            role_id = btn.get("role_id")
            if label and role_id:
                style = btn.get("style", "secondary")
                if style not in {"primary", "secondary", "success", "danger"}: style = "secondary"
                try:
                    clean_buttons.append({
                        "role_id": int(role_id),
                        "label": label,
                        "emoji": str(btn.get("emoji", ""))[:8],
                        "style": style,
                    })
                except (TypeError, ValueError):
                    return jsonify({"error": "role_id inválido"}), 400

    if buttons_supplied:
        ok, role_error = _validate_role_ids(guild_id, [item["role_id"] for item in clean_buttons])
        if not ok:
            return jsonify({"error": role_error}), 400

    async def _update():
        async with _pool.acquire() as conn:
            async with conn.transaction():
                try:
                    result = await conn.execute(
                        """UPDATE autorole_panels SET name=$1, title=$2, description=$3,
                           color=$4, image_url=$5, single_choice=$6, required_role_id=$7, updated_at=NOW()
                           WHERE id=$8 AND guild_id=$9""",
                        name, title, description, color, image_url, single_choice, required_role_id, panel_id, guild_id,
                    )
                except asyncpg.UniqueViolationError:
                    return "Ya existe un panel con ese nombre"
                if result.endswith("0"):
                    return "Panel no encontrado"
                # Solo reemplazar botones cuando el cliente envió una lista.
                if buttons_supplied:
                    existing_count = await conn.fetchval(
                        "SELECT COUNT(*) FROM autorole_buttons WHERE panel_id=$1", panel_id
                    )
                    if existing_count and not clean_buttons:
                        return "La lista de botones llegó vacía; se conservaron los botones existentes"
                    await conn.execute("DELETE FROM autorole_buttons WHERE panel_id=$1", panel_id)
                    for i, btn in enumerate(clean_buttons):
                        await conn.execute(
                            """INSERT INTO autorole_buttons (panel_id, guild_id, role_id, label, emoji, style, position)
                               VALUES ($1,$2,$3,$4,$5,$6,$7)""",
                            panel_id, guild_id, btn["role_id"], btn["label"], btn["emoji"], btn["style"], i,
                        )
            return None

    error = run_async(_update())
    if error == "Panel no encontrado":
        return jsonify({"error": error}), 404
    if error:
        return jsonify({"error": error}), 409
    return jsonify({"ok": True})


@app.delete("/api/autoroles/<int:guild_id>/<int:panel_id>")
@require_auth
def delete_autorole_panel(guild_id, panel_id):
    result = run_async(_execute(
        "DELETE FROM autorole_panels WHERE id=$1 AND guild_id=$2", panel_id, guild_id
    ))
    if result.endswith("0"):
        return jsonify({"error": "Panel no encontrado"}), 404
    return jsonify({"ok": True})


@app.post("/api/autoroles/<int:guild_id>/<int:panel_id>/buttons")
@require_auth
def add_autorole_button(guild_id, panel_id):
    body = request.get_json(force=True) or {}
    label = str(body.get("label", "")).strip()[:40]
    role_id = body.get("role_id")
    if not label or not role_id:
        return jsonify({"error": "label y role_id son obligatorios"}), 400
    try:
        role_id = int(role_id)
    except (TypeError, ValueError):
        return jsonify({"error": "role_id inválido"}), 400
    style = body.get("style", "secondary")
    if style not in {"primary", "secondary", "success", "danger"}: style = "secondary"
    emoji = str(body.get("emoji", ""))[:8]

    ok, role_error = _validate_role_ids(guild_id, [role_id])
    if not ok:
        return jsonify({"error": role_error}), 400

    async def _add():
        panel = await _fetchrow("SELECT id FROM autorole_panels WHERE id=$1 AND guild_id=$2", panel_id, guild_id)
        if not panel:
            return None, "Panel no encontrado"
        count = await _fetchval("SELECT COUNT(*) FROM autorole_buttons WHERE panel_id=$1 AND guild_id=$2", panel_id, guild_id)
        if count >= 25:
            return None, "Máximo 25 botones por panel"
        row = await _fetchrow(
            """INSERT INTO autorole_buttons (panel_id, guild_id, role_id, label, emoji, style, position)
               VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING id""",
            panel_id, guild_id, int(role_id), label, emoji, style, int(count),
        )
        return row["id"], None

    btn_id, error = run_async(_add())
    if error:
        return jsonify({"error": error}), 400
    return jsonify({"ok": True, "id": btn_id}), 201


@app.delete("/api/autoroles/<int:guild_id>/buttons/<int:button_id>")
@require_auth
def delete_autorole_button(guild_id, button_id):
    result = run_async(_execute(
        "DELETE FROM autorole_buttons WHERE id=$1 AND guild_id=$2", button_id, guild_id
    ))
    if result.endswith("0"):
        return jsonify({"error": "Botón no encontrado"}), 404
    return jsonify({"ok": True})

# ── Preguntas programadas ─────────────────────────────────────────────────────
@app.get("/api/channels/<int:guild_id>")
@require_auth
def get_guild_channels(guild_id):
    """Lista canales de texto/anuncios para selectores del dashboard."""
    try:
        channels = run_async(_discord_request(
            "GET", f"https://discord.com/api/v10/guilds/{guild_id}/channels"
        ))
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    categories = {str(c["id"]): c.get("name", "") for c in channels if c.get("type") == 4}
    category_result = [{"id": str(c["id"]), "name": c.get("name", "categoría")} for c in channels if c.get("type") == 4]
    result = []
    for channel in channels:
        if channel.get("type") not in {0, 5}:
            continue
        result.append({
            "id": str(channel["id"]),
            "name": channel.get("name", "canal"),
            "type": channel.get("type"),
            "category": categories.get(str(channel.get("parent_id")), ""),
            "position": channel.get("position", 0),
        })
    result.sort(key=lambda item: (item["category"].lower(), item["position"], item["name"].lower()))
    voice = [
        {"id": str(c["id"]), "name": c.get("name", "voz"), "category": categories.get(str(c.get("parent_id")), ""),
         "position": c.get("position", 0)}
        for c in channels if c.get("type") == 2
    ]
    voice.sort(key=lambda item: (item["category"].lower(), item["position"], item["name"].lower()))
    return jsonify({"channels": result, "voice_channels": voice, "categories": category_result})


@app.get("/api/members/<int:guild_id>")
@require_auth
def get_guild_members(guild_id):
    """Lista miembros para evitar pedir IDs manualmente en el dashboard."""
    if not BOT_TOKEN:
        return jsonify({"error": "Falta BOT_TOKEN en el dashboard"}), 500
    try:
        members = run_async(_discord_request(
            "GET", f"https://discord.com/api/v10/guilds/{guild_id}/members?limit=1000"
        ))
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    result = []
    for member in members or []:
        user = member.get("user", {})
        if user.get("bot"):
            continue
        result.append({"id": str(user.get("id")), "name": user.get("global_name") or user.get("username") or str(user.get("id"))})
    result.sort(key=lambda item: item["name"].lower())
    return jsonify({"members": result})


@app.get("/api/questions/<int:guild_id>")
@require_auth
def get_question_settings(guild_id):
    row = run_async(_fetchrow(
        """SELECT guild_id, channel_id, question_hour, results_hour, frequency_days,
                  enabled, publish_requested, results_requested, image_url_1, image_url_2, image_url_3, last_question_at, updated_at
           FROM question_settings WHERE guild_id=$1""", guild_id
    ))
    if not row:
        return jsonify({
            "guild_id": str(guild_id), "channel_id": "", "question_hour": 12,
            "results_hour": 20, "frequency_days": 1, "enabled": False,
            "publish_requested": False, "results_requested": False,
            "image_url_1": "", "image_url_2": "", "image_url_3": "",
            "active_question": False,
        })
    item = dict(row)
    for key in ("guild_id", "channel_id"):
        if item.get(key) is not None: item[key] = str(item[key])
    for key in ("last_question_at", "updated_at"):
        if item.get(key): item[key] = item[key].isoformat()
    item["active_question"] = bool(run_async(_fetchval(
        "SELECT EXISTS(SELECT 1 FROM questions WHERE guild_id=$1 AND status='open')", guild_id
    )))
    return jsonify(item)


@app.post("/api/questions/<int:guild_id>")
@require_auth
def save_question_settings(guild_id):
    body = request.get_json(force=True) or {}
    channel_id = str(body.get("channel_id", "")).strip()
    if not channel_id.isdigit():
        return jsonify({"error": "Escribe un ID de canal válido"}), 400
    try:
        question_hour = int(body.get("question_hour", 12))
        results_hour = int(body.get("results_hour", 20))
        frequency_days = int(body.get("frequency_days", 1))
    except (TypeError, ValueError):
        return jsonify({"error": "La hora y la frecuencia deben ser números válidos"}), 400
    if not 0 <= question_hour <= 23 or not 0 <= results_hour <= 23:
        return jsonify({"error": "Las horas deben estar entre 00 y 23"}), 400
    if not 1 <= frequency_days <= 365:
        return jsonify({"error": "La frecuencia debe estar entre 1 y 365 días"}), 400
    image_urls = [str(body.get(f"image_url_{index}", "") or "").strip()[:1000] for index in range(1, 4)]
    if any(url and not re.match(r"^https?://[^\s]{1,990}$", url, re.IGNORECASE) for url in image_urls):
        return jsonify({"error": "Cada imagen o GIF debe ser una URL http:// o https:// válida"}), 400
    if not BOT_TOKEN:
        return jsonify({"error": "Falta BOT_TOKEN en el dashboard"}), 500
    try:
        channel = run_async(_discord_request("GET", f"https://discord.com/api/v10/channels/{channel_id}"))
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    if str(channel.get("guild_id")) != str(guild_id):
        return jsonify({"error": "El canal no pertenece a este servidor"}), 400
    if channel.get("type") not in {0, 5, 10, 11, 12}:  # texto, anuncios e hilos
        return jsonify({"error": "Elige un canal de texto o anuncios"}), 400
    enabled = bool(body.get("enabled", False))
    run_async(_execute(
        """INSERT INTO question_settings
           (guild_id, channel_id, question_hour, results_hour, frequency_days, enabled,
            image_url_1, image_url_2, image_url_3, updated_at)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,NOW())
           ON CONFLICT (guild_id) DO UPDATE SET channel_id=EXCLUDED.channel_id,
             question_hour=EXCLUDED.question_hour, results_hour=EXCLUDED.results_hour,
             frequency_days=EXCLUDED.frequency_days, enabled=EXCLUDED.enabled,
             image_url_1=EXCLUDED.image_url_1, image_url_2=EXCLUDED.image_url_2,
             image_url_3=EXCLUDED.image_url_3, updated_at=NOW()""",
        guild_id, int(channel_id), question_hour, results_hour, frequency_days, enabled, *image_urls,
    ))
    return jsonify({"ok": True})


@app.post("/api/questions/<int:guild_id>/test")
@require_auth
def test_questions(guild_id):
    row = run_async(_fetchrow(
        "SELECT channel_id FROM question_settings WHERE guild_id=$1", guild_id
    ))
    if not row or not row["channel_id"]:
        return jsonify({"error": "Guarda primero un canal para Preguntas"}), 400
    run_async(_execute(
        "UPDATE question_settings SET test_requested=TRUE, updated_at=NOW() WHERE guild_id=$1",
        guild_id,
    ))
    return jsonify({"ok": True, "message": "Prueba solicitada; se publicará en menos de un minuto"})


@app.post("/api/questions/<int:guild_id>/publish")
@require_auth
def publish_question_now(guild_id):
    row = run_async(_fetchrow("SELECT channel_id FROM question_settings WHERE guild_id=$1", guild_id))
    if not row or not row["channel_id"]:
        return jsonify({"error": "Guarda primero un canal para Preguntas"}), 400
    active = run_async(_fetchrow("SELECT id FROM questions WHERE guild_id=$1 AND status='open' LIMIT 1", guild_id))
    if active:
        return jsonify({"error": "Ya hay una pregunta abierta; termina sus resultados antes de publicar otra"}), 409
    run_async(_execute(
        "UPDATE question_settings SET publish_requested=TRUE, custom_question='', updated_at=NOW() WHERE guild_id=$1", guild_id
    ))
    return jsonify({"ok": True, "message": "Pregunta generada por IA solicitada; se publicará en menos de un minuto"})


@app.post("/api/questions/<int:guild_id>/custom")
@require_auth
def publish_custom_question(guild_id):
    body = request.get_json(force=True) or {}
    question = " ".join(str(body.get("question", "")).split()).strip()
    if not question:
        return jsonify({"error": "Escribe una pregunta antes de publicarla"}), 400
    if len(question) < 3:
        return jsonify({"error": "La pregunta es demasiado corta"}), 400
    if len(question) > 1000:
        return jsonify({"error": "La pregunta no puede superar 1000 caracteres"}), 400
    row = run_async(_fetchrow("SELECT channel_id FROM question_settings WHERE guild_id=$1", guild_id))
    if not row or not row["channel_id"]:
        return jsonify({"error": "Guarda primero un canal para Preguntas"}), 400
    active = run_async(_fetchrow("SELECT id FROM questions WHERE guild_id=$1 AND status='open' LIMIT 1", guild_id))
    if active:
        return jsonify({"error": "Ya hay una pregunta abierta; termina sus resultados antes de publicar otra"}), 409
    run_async(_execute(
        "UPDATE question_settings SET custom_question=$1, publish_requested=TRUE, updated_at=NOW() WHERE guild_id=$2",
        question, guild_id,
    ))
    return jsonify({"ok": True, "message": "Pregunta personalizada solicitada; se publicará en menos de un minuto"})


@app.post("/api/questions/<int:guild_id>/results")
@require_auth
def publish_question_results_now(guild_id):
    active = run_async(_fetchrow(
        "SELECT id FROM questions WHERE guild_id=$1 AND status='open' ORDER BY created_at ASC LIMIT 1", guild_id
    ))
    if not active:
        return jsonify({"error": "No hay una pregunta abierta para terminar"}), 409
    run_async(_execute(
        "UPDATE question_settings SET results_requested=TRUE, updated_at=NOW() WHERE guild_id=$1", guild_id
    ))
    return jsonify({"ok": True, "message": "Resultados solicitados; se publicarán en menos de un minuto"})


def _moty_datetime(value):
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def select_finalists(rows, limit: int, min_nominations: int):
    """Elige los finalistas de una categoría.

    rows: [(nominee_id, nomination_count), ...] ordenado por nominaciones desc y luego id asc.
    - Solo entran quienes llegan al mínimo de nominaciones. Si menos de 2 lo cumplen, se ignora
      el mínimo (una votación necesita al menos 2 opciones) y se usan los más nominados.
    - Entran los `limit` más nominados y también quienes empaten con el último lugar.
    - Nunca más de 25, el máximo de opciones de un menú de Discord.
    """
    limit = max(2, min(25, int(limit)))
    rows = list(rows)
    eligible = [row for row in rows if row[1] >= int(min_nominations)]
    if len(eligible) < 2:
        eligible = rows
    if len(eligible) > limit:
        cutoff = eligible[limit - 1][1]
        eligible = [row for row in eligible if row[1] >= cutoff]
    return eligible[:25]


@app.get("/api/moty/<int:guild_id>")
@require_auth
def get_moty(guild_id):
    settings = run_async(_fetchrow(
        """SELECT guild_id, channel_id, enabled, nomination_start, nomination_end,
                  voting_start, voting_end, nomination_duration_hours, candidate_limit, min_nominations, image_url, updated_at
           FROM moty_settings WHERE guild_id=$1""", guild_id
    ))
    result = {
        "guild_id": str(guild_id), "channel_id": "", "enabled": False,
        "nomination_duration_hours": 72, "candidate_limit": 5, "min_nominations": 2, "image_url": "", "nomination_start": "", "nomination_end": "", "voting_start": "", "voting_end": "",
        "events": [],
    }
    if settings:
        result.update(dict(settings))
        for key in ("guild_id", "channel_id"):
            if result.get(key) is not None:
                result[key] = str(result[key])
        for key in ("nomination_start", "nomination_end", "voting_start", "voting_end", "updated_at"):
            if result.get(key):
                result[key] = result[key].isoformat()
    now = datetime.now(timezone.utc)
    event_rows = run_async(_fetch(
        """SELECT id, nomination_start, nomination_end, voting_start, voting_end, status, cancelled, is_test
           FROM moty_events WHERE guild_id=$1 ORDER BY created_at DESC LIMIT 15""", guild_id
    ))
    event_ids = [int(row["id"]) for row in event_rows]
    candidate_rows, nomination_rows, nominator_rows, voter_rows = [], [], [], []
    if event_ids:
        candidate_rows = run_async(_fetch(
            """SELECT c.id AS candidate_id, c.event_id, c.nominee_id, c.nomination_count, c.rank, c.category,
                      (SELECT COUNT(*) FROM moty_votes mv
                        WHERE mv.candidate_id=c.id AND mv.category=c.category)::int AS vote_count
               FROM moty_candidates c WHERE c.event_id = ANY($1::bigint[])
               ORDER BY c.event_id, c.category, c.rank""", event_ids
        ))
        # Nominaciones en vivo: antes el dashboard solo leía moty_candidates, que
        # se llena únicamente cuando el bot publica la votación.
        nomination_rows = run_async(_fetch(
            """SELECT event_id, category, nominee_id, COUNT(*)::int AS nomination_count
               FROM moty_nominations WHERE event_id = ANY($1::bigint[])
               GROUP BY event_id, category, nominee_id
               ORDER BY event_id, category, nomination_count DESC, nominee_id ASC""", event_ids
        ))
        nominator_rows = run_async(_fetch(
            """SELECT event_id, category, COUNT(DISTINCT nominator_id)::int AS total
               FROM moty_nominations WHERE event_id = ANY($1::bigint[]) GROUP BY event_id, category""", event_ids
        ))
        voter_rows = run_async(_fetch(
            """SELECT event_id, category, COUNT(DISTINCT voter_id)::int AS total
               FROM moty_votes WHERE event_id = ANY($1::bigint[]) GROUP BY event_id, category""", event_ids
        ))
    grouped = {}
    for row in event_rows:
        event_id = str(row["id"])
        # La votación se considera cerrada en cuanto llega voting_end, sin esperar
        # al siguiente ciclo del scheduler del bot (hasta 60 s).
        voting_closed = row["status"] == "finished" or (
            row["status"] == "voting" and row["voting_end"] <= now
        )
        grouped[event_id] = {
            "id": event_id, "status": "cancelled" if row["cancelled"] else row["status"],
            "is_test": bool(row["is_test"]), "voting_closed": bool(voting_closed) and not row["cancelled"],
            "nomination_start": row["nomination_start"].isoformat(),
            "nomination_end": row["nomination_end"].isoformat(),
            "voting_start": row["voting_start"].isoformat(),
            "voting_end": row["voting_end"].isoformat(),
            "candidates": [], "nominations": [], "participation": {},
        }
    for row in candidate_rows:
        event = grouped.get(str(row["event_id"]))
        if event is None:
            continue
        event["candidates"].append({
            "candidate_id": str(row["candidate_id"]), "nominee_id": str(row["nominee_id"]),
            "rank": row["rank"], "nomination_count": row["nomination_count"],
            "category": row["category"] or "mejor_miembro",
            "user_name": None, "avatar": None, "vote_count": row["vote_count"],
        })
    rules = (int(result.get("candidate_limit") or 5), int(result.get("min_nominations") or 2))
    by_group = {}
    for row in nomination_rows:
        by_group.setdefault((str(row["event_id"]), row["category"] or "mejor_miembro"), []).append(row)
    for (event_id, category), group in by_group.items():
        event = grouped.get(event_id)
        if event is None:
            continue
        passing = {str(n) for n, _ in select_finalists(
            [(row["nominee_id"], row["nomination_count"]) for row in group], *rules)}
        for row in group[:25]:
            event["nominations"].append({
                "nominee_id": str(row["nominee_id"]), "category": category,
                "nomination_count": row["nomination_count"], "user_name": None, "avatar": None,
                "advances": str(row["nominee_id"]) in passing,
            })
    for key, rows in (("nominators", nominator_rows), ("voters", voter_rows)):
        for row in rows:
            event = grouped.get(str(row["event_id"]))
            if event is not None:
                category = row["category"] or "mejor_miembro"
                event["participation"].setdefault(category, {"nominators": 0, "voters": 0})[key] = row["total"]
    # Resolver los IDs de Discord a nombres para que el staff no tenga que
    # interpretar identificadores numéricos en la tabla.
    nominee_ids = {
        item["nominee_id"] for event in grouped.values()
        for item in event["candidates"] + event["nominations"]
    }
    users = run_async(_fetch_users(list(nominee_ids))) if nominee_ids else {}
    for event in grouped.values():
        for item in event["candidates"] + event["nominations"]:
            user = users.get(str(item["nominee_id"])) or users.get(item["nominee_id"]) or {}
            item["user_name"] = user.get("name") or item["nominee_id"]
            item["avatar"] = user.get("avatar")
        if event["voting_closed"]:
            for category in {candidate["category"] for candidate in event["candidates"]}:
                rows = [c for c in event["candidates"] if c["category"] == category]
                highest = max((c["vote_count"] for c in rows), default=0)
                for candidate in rows:
                    candidate["winner"] = highest > 0 and candidate["vote_count"] == highest
    result["events"] = list(grouped.values())
    return jsonify(result)


@app.post("/api/moty/<int:guild_id>")
@require_auth
def save_moty(guild_id):
    body = request.get_json(force=True) or {}
    channel_id = str(body.get("channel_id", "")).strip()
    if not channel_id.isdigit():
        return jsonify({"error": "Selecciona un canal válido"}), 400
    try:
        duration_hours = int(body.get("nomination_duration_hours", 72))
    except (TypeError, ValueError):
        return jsonify({"error": "La duración de nominaciones debe ser un número entero de horas"}), 400
    if duration_hours < 1 or duration_hours > 720:
        return jsonify({"error": "La duración debe estar entre 1 y 720 horas"}), 400
    try:
        candidate_limit = int(body.get("candidate_limit", 5))
        min_nominations = int(body.get("min_nominations", 2))
    except (TypeError, ValueError):
        return jsonify({"error": "El top y el mínimo de nominaciones deben ser números enteros"}), 400
    if candidate_limit < 2 or candidate_limit > 25:
        return jsonify({"error": "El top de finalistas debe estar entre 2 y 25"}), 400
    if min_nominations < 1 or min_nominations > 10:
        return jsonify({"error": "El mínimo de nominaciones debe estar entre 1 y 10"}), 400
    image_url = str(body.get("image_url", "") or "").strip()[:1000]
    if image_url and not re.match(r"^https?://[^\s]{1,990}$", image_url, re.IGNORECASE):
        return jsonify({"error": "La imagen debe ser una URL http:// o https:// válida"}), 400
    if not BOT_TOKEN:
        return jsonify({"error": "Falta BOT_TOKEN en el dashboard"}), 500
    try:
        channel = run_async(_discord_request("GET", f"https://discord.com/api/v10/channels/{channel_id}"))
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    if str(channel.get("guild_id")) != str(guild_id) or channel.get("type") not in {0, 5, 10, 11, 12}:
        return jsonify({"error": "Elige un canal de texto de este servidor"}), 400

    # Guardar solo prepara la configuración. El botón INICIAR MOTY crea el ciclo.
    run_async(_execute(
        """INSERT INTO moty_settings
           (guild_id, channel_id, enabled, nomination_start, nomination_end, voting_start, voting_end,
            nomination_duration_hours, candidate_limit, min_nominations, image_url, updated_at)
           VALUES ($1,$2,FALSE,NULL,NULL,NULL,NULL,$3,$4,$5,$6,NOW())
           ON CONFLICT (guild_id) DO UPDATE SET channel_id=EXCLUDED.channel_id,
             enabled=moty_settings.enabled, nomination_start=moty_settings.nomination_start,
             nomination_end=moty_settings.nomination_end, voting_start=moty_settings.voting_start,
             voting_end=moty_settings.voting_end,
             nomination_duration_hours=EXCLUDED.nomination_duration_hours,
             candidate_limit=EXCLUDED.candidate_limit, min_nominations=EXCLUDED.min_nominations,
             image_url=EXCLUDED.image_url, updated_at=NOW()""",
        guild_id, int(channel_id), duration_hours, candidate_limit, min_nominations, image_url,
    ))
    return jsonify({"ok": True, "started": False, "nomination_duration_hours": duration_hours,
                    "candidate_limit": candidate_limit, "min_nominations": min_nominations,
                    "message": "Configuración guardada. Pulsa INICIAR MOTY para comenzar."})


@app.post("/api/moty/<int:guild_id>/start")
@require_auth
def start_moty(guild_id):
    """Inicia un ciclo nuevo usando la configuración previamente guardada."""
    settings = run_async(_fetchrow(
        "SELECT channel_id, nomination_duration_hours, enabled FROM moty_settings WHERE guild_id=$1",
        guild_id,
    ))
    if not settings or not settings["channel_id"]:
        return jsonify({"error": "Guarda primero la configuración y selecciona un canal"}), 400
    if settings["enabled"]:
        return jsonify({"error": "El MOTY ya está iniciado"}), 409
    start_time = datetime.now(timezone.utc)
    # Las fechas se conservan para compatibilidad, pero las etapas normales
    # avanzan exclusivamente mediante los botones del dashboard.
    nomination_end = start_time + timedelta(days=3650)
    voting_start = nomination_end
    voting_end = nomination_end
    run_async(_execute(
        """UPDATE moty_settings SET enabled=TRUE, nomination_start=$2, nomination_end=$3,
           voting_start=$4, voting_end=$5, updated_at=NOW() WHERE guild_id=$1""",
        guild_id, start_time, nomination_end, voting_start, voting_end,
    ))
    return jsonify({"ok": True, "started": True, "message": "MOTY iniciado. Las nominaciones ya están abiertas."})


@app.post("/api/moty/<int:guild_id>/end-nominations")
@require_auth
def end_moty_nominations(guild_id):
    event = run_async(_fetchrow(
        """SELECT id FROM moty_events WHERE guild_id=$1 AND is_test=FALSE
           AND status='nominations' ORDER BY created_at DESC LIMIT 1""", guild_id
    ))
    if not event:
        return jsonify({"error": "No hay nominaciones activas para terminar"}), 409
    now = datetime.now(timezone.utc)
    run_async(_execute(
        "UPDATE moty_events SET nomination_end=$2, status='between' WHERE id=$1", event["id"], now
    ))
    run_async(_execute(
        "UPDATE moty_settings SET nomination_end=$2, updated_at=NOW() WHERE guild_id=$1", guild_id, now
    ))
    return jsonify({"ok": True, "message": "Nominaciones terminadas. Ahora puedes iniciar las votaciones finales."})


@app.post("/api/moty/<int:guild_id>/start-voting")
@require_auth
def start_moty_voting(guild_id):
    event = run_async(_fetchrow(
        """SELECT id FROM moty_events WHERE guild_id=$1 AND is_test=FALSE
           AND status='between' ORDER BY created_at DESC LIMIT 1""", guild_id
    ))
    if not event:
        return jsonify({"error": "Primero termina las nominaciones"}), 409
    now = datetime.now(timezone.utc)
    far_end = now + timedelta(days=3650)
    run_async(_execute(
        "UPDATE moty_events SET voting_start=$2, voting_end=$3, status='voting' WHERE id=$1",
        event["id"], now, far_end,
    ))
    run_async(_execute(
        "UPDATE moty_settings SET voting_start=$2, voting_end=$3, updated_at=NOW() WHERE guild_id=$1",
        guild_id, now, far_end,
    ))
    return jsonify({"ok": True, "message": "Votaciones finales iniciadas. El panel aparecerá en unos segundos."})


@app.post("/api/moty/<int:guild_id>/end-voting")
@require_auth
def end_moty_voting(guild_id):
    event = run_async(_fetchrow(
        """SELECT id FROM moty_events WHERE guild_id=$1 AND is_test=FALSE
           AND status='voting' ORDER BY created_at DESC LIMIT 1""", guild_id
    ))
    if not event:
        return jsonify({"error": "No hay una votación activa para terminar"}), 409
    now = datetime.now(timezone.utc)
    run_async(_execute("UPDATE moty_events SET voting_end=$2 WHERE id=$1", event["id"], now))
    run_async(_execute(
        "UPDATE moty_settings SET voting_end=$2, updated_at=NOW() WHERE guild_id=$1", guild_id, now
    ))
    return jsonify({"ok": True, "message": "Votaciones terminadas. Abo enviará un mensaje de buena suerte y los resultados quedarán disponibles solo en el dashboard."})


@app.post("/api/moty/<int:guild_id>/refresh-panel")
@require_auth
def refresh_moty_panel(guild_id):
    """Pide al bot que reconstruya el panel activo sin tocar nominaciones, candidatos ni votos."""
    event = run_async(_fetchrow(
        """SELECT id, status FROM moty_events WHERE guild_id=$1 AND is_test=FALSE AND cancelled=FALSE
           AND status IN ('nominations','voting') ORDER BY created_at DESC LIMIT 1""", guild_id
    ))
    if not event:
        return jsonify({"error": "No hay un panel de nominaciones o votación activo para actualizar"}), 409
    run_async(_execute("UPDATE moty_events SET panel_refresh_requested=TRUE WHERE id=$1", event["id"]))
    panel = "nominaciones" if event["status"] == "nominations" else "votación"
    return jsonify({"ok": True, "message": f"Actualización solicitada. El panel de {panel} se actualizará en menos de un minuto; las nominaciones y los votos se conservan."})


@app.post("/api/moty/<int:guild_id>/stop")
@require_auth
def stop_moty(guild_id):
    """Cancela el ciclo activo sin borrar nominaciones, candidatos ni votos."""
    settings = run_async(_fetchrow(
        "SELECT enabled FROM moty_settings WHERE guild_id=$1", guild_id
    ))
    if not settings or not settings["enabled"]:
        return jsonify({"error": "No hay un MOTY activo que detener"}), 409
    run_async(_execute(
        """UPDATE moty_events SET status='finished', cancelled=TRUE
           WHERE guild_id=$1 AND is_test=FALSE AND status IN ('nominations','between','voting')""",
        guild_id,
    ))
    run_async(_execute(
        """UPDATE moty_settings SET enabled=FALSE, nomination_start=NULL, nomination_end=NULL,
           voting_start=NULL, voting_end=NULL, updated_at=NOW() WHERE guild_id=$1""",
        guild_id,
    ))
    return jsonify({"ok": True, "stopped": True,
                    "message": "MOTY detenido. Se conservaron sus datos y resultados."})


@app.post("/api/moty/<int:guild_id>/test")
@require_auth
def test_moty(guild_id):
    """Crea un ciclo aislado: nominaciones 2 min, espera 2 min, votación 2 min."""
    body = request.get_json(force=True) or {}
    channel_id = str(body.get("channel_id", "")).strip()
    if not channel_id.isdigit():
        return jsonify({"error": "Selecciona un canal válido"}), 400
    if not BOT_TOKEN:
        return jsonify({"error": "Falta BOT_TOKEN en el dashboard"}), 500
    try:
        channel = run_async(_discord_request("GET", f"https://discord.com/api/v10/channels/{channel_id}"))
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    if str(channel.get("guild_id")) != str(guild_id) or channel.get("type") not in {0, 5, 10, 11, 12}:
        return jsonify({"error": "Elige un canal de texto de este servidor"}), 400
    start_time = datetime.now(timezone.utc)
    nomination_end = start_time + timedelta(minutes=2)
    voting_start = nomination_end + timedelta(minutes=2)
    voting_end = voting_start + timedelta(minutes=2)
    event_id = run_async(_fetchval(
        """INSERT INTO moty_events
           (guild_id, channel_id, nomination_start, nomination_end, voting_start, voting_end, is_test)
           VALUES ($1,$2,$3,$4,$5,$6,TRUE) RETURNING id""",
        guild_id, int(channel_id), start_time, nomination_end, voting_start, voting_end,
    ))
    return jsonify({"ok": True, "event_id": str(event_id), "step_minutes": 2,
                    "message": "Prueba iniciada: nominaciones 2 min, espera 2 min y votación 2 min."})


# ── Stats ─────────────────────────────────────────────────────────────────────
@app.get("/api/statistics/<int:guild_id>")
@require_auth
def get_statistics_settings(guild_id):
    rows = run_async(_fetch(
        "SELECT channel_id::text AS channel_id FROM statistics_excluded_channels WHERE guild_id=$1 ORDER BY channel_id",
        guild_id,
    ))
    return jsonify({"guild_id": str(guild_id), "excluded_channel_ids": [row["channel_id"] for row in rows]})


@app.post("/api/statistics/<int:guild_id>")
@require_auth
def save_statistics_settings(guild_id):
    body = request.get_json(force=True) or {}
    raw_ids = body.get("excluded_channel_ids", [])
    if not isinstance(raw_ids, list):
        return jsonify({"error": "La lista de canales excluidos no es válida"}), 400
    channel_ids = sorted({str(value).strip() for value in raw_ids if str(value).strip()})
    if len(channel_ids) > 100 or any(not value.isdigit() for value in channel_ids):
        return jsonify({"error": "Puedes excluir hasta 100 canales y cada ID debe ser válido"}), 400
    if not BOT_TOKEN:
        return jsonify({"error": "Falta BOT_TOKEN en el dashboard"}), 500
    try:
        channels = run_async(_discord_request(
            "GET", f"https://discord.com/api/v10/guilds/{guild_id}/channels"
        ))
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    allowed = {str(channel["id"]) for channel in channels if channel.get("type") in {0, 5}}
    invalid = [channel_id for channel_id in channel_ids if channel_id not in allowed]
    if invalid:
        return jsonify({"error": "Uno o más canales no pertenecen a este servidor o no son de texto"}), 400
    values = [int(channel_id) for channel_id in channel_ids]
    run_async(_execute("DELETE FROM statistics_excluded_channels WHERE guild_id=$1", guild_id))
    if values:
        run_async(_execute(
            """INSERT INTO statistics_excluded_channels (guild_id, channel_id)
               SELECT $1, UNNEST($2::bigint[])
               ON CONFLICT (guild_id, channel_id) DO NOTHING""",
            guild_id, values,
        ))
    return jsonify({"ok": True, "excluded_channel_ids": channel_ids})


@app.get("/api/stats/<int:guild_id>/messages")
@require_auth
def get_message_details(guild_id):
    """Detalle de los mensajes del día actual en la zona horaria de México."""
    # hours_only=1: el resumen solo necesita la gráfica por hora, sin el ranking de usuarios.
    hours_only = request.args.get("hours_only") == "1"
    rows = []
    if not hours_only:
        rows = run_async(_fetch(
            """SELECT user_id::text AS user_id, COUNT(*)::int AS count
               FROM message_events
               WHERE guild_id=$1
                 AND created_at >= date_trunc('day', NOW() AT TIME ZONE 'America/Mexico_City')
                                  AT TIME ZONE 'America/Mexico_City'
                 AND NOT EXISTS (
                     SELECT 1 FROM statistics_excluded_channels x
                     WHERE x.guild_id=message_events.guild_id AND x.channel_id=message_events.channel_id
                 )
               GROUP BY user_id ORDER BY count DESC, user_id LIMIT 25""", guild_id
        ))
    hours = run_async(_fetch(
        """WITH bounds AS (
             SELECT date_trunc('day', NOW() AT TIME ZONE 'America/Mexico_City') AS start_local,
                    date_trunc('hour', NOW() AT TIME ZONE 'America/Mexico_City') AS end_local
           ), buckets AS (
             SELECT generate_series(start_local, end_local, INTERVAL '1 hour') AS bucket
             FROM bounds
           )
           SELECT to_char(b.bucket, 'HH24:00') AS hour,
                  COALESCE(COUNT(m.id), 0)::int AS count
           FROM buckets b
           LEFT JOIN message_events m
            ON m.guild_id=$1
            AND m.created_at >= (b.bucket AT TIME ZONE 'America/Mexico_City')
            AND m.created_at < ((b.bucket + INTERVAL '1 hour') AT TIME ZONE 'America/Mexico_City')
            AND NOT EXISTS (
                SELECT 1 FROM statistics_excluded_channels x
                WHERE x.guild_id=m.guild_id AND x.channel_id=m.channel_id
            )
           GROUP BY b.bucket ORDER BY b.bucket""", guild_id
    ))
    # El total sale de las horas (todos los mensajes), no del top 25 de usuarios.
    total = sum(row["count"] for row in hours)
    users = run_async(_fetch_users([str(row["user_id"]) for row in rows])) if rows else {}
    result_users = []
    for row in rows:
        user_id = str(row["user_id"])
        user = users.get(user_id, {})
        result_users.append({
            "user_id": user_id,
            "name": user.get("name") or user_id,
            "avatar": user.get("avatar"),
            "count": row["count"],
            "percent": round((row["count"] * 100 / total), 1) if total else 0,
        })
    return jsonify({"total": total, "users": result_users,
                    "hours": [{"hour": row["hour"], "count": row["count"]} for row in hours]})


@app.get("/api/stats/<int:guild_id>")
@require_auth
def get_stats(guild_id):
    status = run_async(_fetchrow("SELECT version, online, guild_count, user_count, started_at, last_seen, (online AND last_seen > NOW() - INTERVAL '90 seconds') AS live FROM bot_status WHERE id=1"))
    activity = dict(status) if status else {"version":"2.0","online":False,"guild_count":0,"user_count":0,"started_at":None,"last_seen":None,"live":False}
    for key in ("started_at", "last_seen"):
        if activity.get(key): activity[key] = activity[key].isoformat()
    activity["online"] = bool(activity.get("live"))
    activity.pop("live", None)
    return jsonify({
        "messages_day": run_async(_fetchval("""SELECT COUNT(*) FROM message_events
            WHERE guild_id=$1
              AND created_at >= date_trunc('day', NOW() AT TIME ZONE 'America/Mexico_City')
                               AT TIME ZONE 'America/Mexico_City'
              AND NOT EXISTS (
                  SELECT 1 FROM statistics_excluded_channels x
                  WHERE x.guild_id=message_events.guild_id AND x.channel_id=message_events.channel_id
              )""", guild_id)),
        "members_new_day": run_async(_fetchval("""SELECT COUNT(*) FROM member_joins
            WHERE guild_id=$1
              AND created_at >= date_trunc('day', NOW() AT TIME ZONE 'America/Mexico_City')
                               AT TIME ZONE 'America/Mexico_City'""", guild_id)),
        "warns_total": run_async(_fetchval("SELECT COUNT(*) FROM warns WHERE guild_id=$1", guild_id)),
        "tickets_open": run_async(_fetchval("SELECT COUNT(*) FROM tickets WHERE guild_id=$1 AND status='open'", guild_id)),
        "exceptions_count": run_async(_fetchval("SELECT COUNT(*) FROM purge_exceptions WHERE guild_id=$1", guild_id)),
        "memory_users": run_async(_fetchval("SELECT COUNT(DISTINCT user_id) FROM memory WHERE guild_id=$1", guild_id)),
        "bot": activity,
    })


# ── Resumen: series, actividad y usuarios ─────────────────────────────────────
def _series(table, guild_id):
    rows = run_async(_fetch(
        f"""SELECT to_char(d::date,'DD/MM') AS day, COALESCE(c.n,0)::int AS n
            FROM generate_series(
                (date_trunc('day', NOW() AT TIME ZONE 'America/Mexico_City') - INTERVAL '13 days')::date,
                date_trunc('day', NOW() AT TIME ZONE 'America/Mexico_City')::date,
                '1 day'
            ) d
            LEFT JOIN (SELECT (created_at AT TIME ZONE 'America/Mexico_City')::date AS day, COUNT(*) n FROM {table}
                       WHERE guild_id=$1
                         AND created_at >= (date_trunc('day', NOW() AT TIME ZONE 'America/Mexico_City') - INTERVAL '13 days')
                                             AT TIME ZONE 'America/Mexico_City'
                       GROUP BY 1) c
              ON c.day = d::date ORDER BY d""", guild_id))
    return [{"day": r["day"], "n": r["n"]} for r in rows]

@app.get("/api/overview/<int:guild_id>")
@require_auth
def get_overview(guild_id):
    out = {}
    for key, table in (("tickets", "tickets"), ("warns", "warns")):
        ser = _series(table, guild_id)
        vals = [x["n"] for x in ser]
        out[key] = {"series": ser, "last7": sum(vals[7:]), "prev7": sum(vals[:7])}
    return jsonify(out)

@app.get("/api/activity/<int:guild_id>")
@require_auth
def get_activity(guild_id):
    rows = run_async(_fetch(
        """(SELECT 'ticket' AS kind, opener_id AS uid, title AS text, created_at FROM tickets WHERE guild_id=$1)
           UNION ALL
           (SELECT 'warn', user_id, reason, created_at FROM warns WHERE guild_id=$1)
           ORDER BY created_at DESC LIMIT 10""", guild_id))
    return jsonify({"events": [{"kind": r["kind"], "uid": str(r["uid"]), "text": r["text"][:120],
                                "at": r["created_at"].isoformat()} for r in rows]})

_USER_CACHE = {}
async def _fetch_users(ids):
    import asyncio
    async def one(i):
        if i in _USER_CACHE: return i, _USER_CACHE[i]
        try:
            u = await _discord_request("GET", f"https://discord.com/api/v10/users/{i}")
            av = (f"https://cdn.discordapp.com/avatars/{i}/{u['avatar']}.png?size=64" if u.get("avatar")
                  else f"https://cdn.discordapp.com/embed/avatars/{(int(i) >> 22) % 6}.png")
            _USER_CACHE[i] = {"name": u.get("global_name") or u.get("username") or i, "avatar": av}
            return i, _USER_CACHE[i]
        except Exception:
            return i, {"name": None, "avatar": None}
    return dict(await asyncio.gather(*(one(i) for i in ids)))

@app.get("/api/users/<int:guild_id>")
@require_auth
def get_users(guild_id):
    ids = [i for i in request.args.get("ids", "").split(",") if i.isdigit()][:25]
    return jsonify(run_async(_fetch_users(ids)) if ids else {})


# ── Memoria IA ────────────────────────────────────────────────────────────────
@app.delete("/api/memory/<int:guild_id>/<int:user_id>")
@require_auth
def clear_user_memory(guild_id, user_id):
    run_async(_execute("DELETE FROM memory WHERE guild_id=$1 AND user_id=$2", guild_id, user_id))
    return jsonify({"ok": True})


@app.delete("/api/memory/all/<int:guild_id>")
@require_auth
def clear_all_memory(guild_id):
    run_async(_execute("DELETE FROM memory WHERE guild_id=$1", guild_id))
    return jsonify({"ok": True})


# ── Yuri ─────────────────────────────────────────────────────────────────────
YURI_PRIVACIES = {"public", "private", "allowlist"}
YURI_MODULES = {
    "levels": "Niveles y XP",
    "rooms": "Salas temporales",
    "welcome": "Bienvenida y despedida",
    "boosts": "Boosts",
}


async def _yuri_guild_channels(guild_id):
    channels = await _discord_request("GET", f"https://discord.com/api/v10/guilds/{guild_id}/channels")
    return {str(c["id"]): c for c in channels}


def _yuri_opt_int(value, label, allowed_types, channels):
    raw = str(value or "").strip()
    if not raw:
        return None
    if not raw.isdigit() or raw not in channels or channels[raw].get("type") not in allowed_types:
        raise ValueError(f"El canal de {label} no es válido para este servidor")
    return int(raw)


@app.get("/api/yuri/<int:guild_id>")
@require_auth
def get_yuri_config(guild_id):
    row = run_async(_fetchrow("SELECT * FROM yumi_voice_config WHERE guild_id=$1", guild_id))
    level_row = run_async(_fetchrow("SELECT * FROM yumi_level_config WHERE guild_id=$1", guild_id))
    ranking = run_async(_fetch(
        "SELECT user_id, xp, level, streak FROM yumi_user_stats WHERE guild_id=$1 ORDER BY xp DESC LIMIT 10", guild_id))
    totals = run_async(_fetchrow(
        """SELECT COUNT(*)::int AS users, COALESCE(SUM(message_xp),0)::bigint AS message_xp,
                  COALESCE(SUM(voice_xp),0)::bigint AS voice_xp,
                  COUNT(*) FILTER (WHERE last_active_date >= CURRENT_DATE)::int AS active_today
           FROM yumi_user_stats WHERE guild_id=$1""", guild_id))
    config = {key: row[key] for key in row.keys()} if row else {}
    for key in ("creator_channel_id", "category_id", "welcome_channel_id", "farewell_channel_id", "levelup_channel_id"):
        config[key] = str(config[key]) if config.get(key) else None
    level_defaults = {
        "messages_enabled": True, "voice_enabled": True, "message_xp_min": 15, "message_xp_max": 25,
        "message_cooldown": 60, "voice_xp_min": 10, "voice_xp_max": 20, "voice_interval": 60,
        "min_message_length": 3, "no_solo_voice": True, "ignore_deafened": True,
        "levelup_message": "✨ {user} subió al nivel **{level}**.", "mention_user": True, "stack_rewards": True,
    }
    level_config = level_defaults | ({key: level_row[key] for key in level_row.keys()} if level_row else {})
    return jsonify({
        "config": config,
        "level_config": level_config,
        "ranking": [{"user_id": str(r["user_id"]), "xp": int(r["xp"]), "level": r["level"], "streak": r["streak"]} for r in ranking],
        "totals": dict(totals) if totals else {},
    })


@app.get("/api/yuri/<int:guild_id>/modules")
@require_auth
def get_yuri_modules(guild_id):
    rows = run_async(_fetch(
        "SELECT module, enabled FROM yumi_module_config WHERE guild_id=$1", guild_id))
    saved = {str(row["module"]): bool(row["enabled"]) for row in rows}
    return jsonify({"modules": [
        {"key": key, "name": name, "enabled": saved.get(key, True)}
        for key, name in YURI_MODULES.items()
    ]})


@app.get("/api/yuri/<int:guild_id>/boosts")
@require_auth
def get_yuri_boosts(guild_id):
    row = run_async(_fetchrow("SELECT * FROM yumi_boost_config WHERE guild_id=$1", guild_id))
    config = dict(row) if row else {}
    if config.get("channel_id"):
        config["channel_id"] = str(config["channel_id"])
    return jsonify({"config": config})


@app.post("/api/yuri/<int:guild_id>/boosts")
@require_auth
def save_yuri_boosts(guild_id):
    body = request.get_json(force=True) or {}
    try:
        channels = run_async(_yuri_guild_channels(guild_id))
        channel_id = _yuri_opt_int(body.get("channel_id"), "Boosts", {0, 5}, channels)
        mode = str(body.get("mode") or "embed").strip().lower()
        if mode not in {"embed", "text"}:
            raise ValueError("El formato de Boosts no es válido")
        title = str(body.get("title") or "¡Gracias por impulsar {server}!").strip()[:256]
        message = str(body.get("message") or "¡Gracias {user} por impulsar **{server}**!").strip()[:2000]
        footer = str(body.get("footer") or "Boosts del servidor: {boost_count}").strip()[:2048]
        image_url = str(body.get("image_url") or "").strip()[:1000]
        thumbnail_url = str(body.get("thumbnail_url") or "").strip()[:1000]
        for label, url in (("imagen", image_url), ("miniatura", thumbnail_url)):
            if url and not url.startswith(("http://", "https://")):
                raise ValueError(f"La URL de {label} debe usar http:// o https://")
        color = str(body.get("color") or "#F47FFF").strip().upper()
        if not re.fullmatch(r"#[0-9A-F]{6}", color):
            raise ValueError("El color de Boosts debe tener formato #RRGGBB")
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    run_async(_execute(
        """INSERT INTO yumi_boost_config
           (guild_id, enabled, channel_id, mode, title, message, image_url, thumbnail_url, color, footer, timestamp, updated_at)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,NOW())
           ON CONFLICT (guild_id) DO UPDATE SET enabled=EXCLUDED.enabled, channel_id=EXCLUDED.channel_id,
             mode=EXCLUDED.mode, title=EXCLUDED.title, message=EXCLUDED.message, image_url=EXCLUDED.image_url,
             thumbnail_url=EXCLUDED.thumbnail_url, color=EXCLUDED.color, footer=EXCLUDED.footer,
             timestamp=EXCLUDED.timestamp, updated_at=NOW()""",
        guild_id, bool(body.get("enabled", False)), channel_id, mode, title, message,
        image_url, thumbnail_url, color, footer, bool(body.get("timestamp", True)),
    ))
    return jsonify({"ok": True})


@app.post("/api/yuri/<int:guild_id>/boosts/test")
@require_auth
def test_yuri_boosts(guild_id):
    config = run_async(_fetchrow("SELECT * FROM yumi_boost_config WHERE guild_id=$1 AND enabled=TRUE", guild_id))
    if not config or not config["channel_id"]:
        return jsonify({"error": "Guarda, activa Boosts y selecciona un canal primero"}), 400
    user = flask_session.get("discord_user") or {}
    username = str(user.get("username") or "Usuario")[:80]
    user_id = str(user.get("id") or "")
    mention = f"<@{user_id}>" if user_id.isdigit() else username
    values = {"user": username, "username": username, "server": "este servidor", "member_count": "—", "mention": mention, "boost_count": "prueba", "boost_level": "—", "boost_total": "prueba", "newline": "\\n"}
    def render(value):
        result = str(value or "")
        for key, val in values.items(): result = result.replace("{" + key + "}", val)
        return result
    mode = str(config["mode"] or "embed")
    message = render(config["message"])
    allowed = {"users": [user_id]} if user_id.isdigit() else {"parse": []}
    if mode == "text":
        payload = {"content": f"{mention} {message}"[:2000], "allowed_mentions": allowed}
    else:
        try: color = int(str(config["color"] or "#F47FFF").lstrip("#"), 16)
        except (TypeError, ValueError): color = 0xF47FFF
        embed = {"title": render(config["title"])[:256], "description": message[:4096], "color": color}
        if config["image_url"]: embed["image"] = {"url": str(config["image_url"])}
        if config["thumbnail_url"]: embed["thumbnail"] = {"url": str(config["thumbnail_url"])}
        else: embed["thumbnail"] = {"url": f"https://cdn.discordapp.com/embed/avatars/0.png"}
        if config["footer"]: embed["footer"] = {"text": render(config["footer"])[:2048]}
        if config["timestamp"]: embed["timestamp"] = datetime.now(timezone.utc).isoformat()
        payload = {"content": mention, "embeds": [embed], "allowed_mentions": allowed}
    try:
        run_async(_discord_request("POST", f"https://discord.com/api/v10/channels/{int(config['channel_id'])}/messages", payload))
    except (RuntimeError, ValueError) as error:
        return jsonify({"error": str(error)}), 502
    return jsonify({"ok": True, "message": "Prueba de Boosts enviada"})


@app.post("/api/yuri/<int:guild_id>/modules")
@require_auth
def save_yuri_modules(guild_id):
    body = request.get_json(force=True) or {}
    values = body.get("modules")
    if not isinstance(values, dict):
        return jsonify({"error": "La configuración de módulos no es válida"}), 400
    unknown = [str(key) for key in values if str(key) not in YURI_MODULES]
    if unknown:
        return jsonify({"error": "Módulo no válido: " + ", ".join(unknown)}), 400
    async def _save():
        async with _pool.acquire() as conn:
            async with conn.transaction():
                for key in YURI_MODULES:
                    if key in values:
                        await conn.execute(
                            """INSERT INTO yumi_module_config (guild_id, module, enabled)
                               VALUES ($1,$2,$3)
                               ON CONFLICT (guild_id,module) DO UPDATE
                               SET enabled=EXCLUDED.enabled, updated_at=NOW()""",
                            guild_id, key, bool(values[key]),
                        )
    run_async(_save())
    return jsonify({"ok": True})


@app.post("/api/yuri/<int:guild_id>")
@require_auth
def save_yuri_config(guild_id):
    body = request.get_json(force=True) or {}
    try:
        channels = run_async(_yuri_guild_channels(guild_id))
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    try:
        creator = _yuri_opt_int(body.get("creator_channel_id"), "creador", {2}, channels)
        category = _yuri_opt_int(body.get("category_id"), "categoría", {4}, channels)
        welcome = _yuri_opt_int(body.get("welcome_channel_id"), "bienvenida", {0, 5}, channels)
        farewell = _yuri_opt_int(body.get("farewell_channel_id"), "despedida", {0, 5}, channels)
        levelup = _yuri_opt_int(body.get("levelup_channel_id"), "anuncios de nivel", {0, 5}, channels)
        welcome_mode = str(body.get("welcome_mode") or "embed").strip().lower()
        if welcome_mode not in {"embed", "text"}:
            raise ValueError("El formato de bienvenida no es válido")
        welcome_title = str(body.get("welcome_title") or "Bienvenido, {user}").strip()[:256]
        welcome_message = str(body.get("welcome_message") or "Llegaste a **{server}**.").strip()[:2000]
        welcome_image_url = str(body.get("welcome_image_url") or "").strip()[:1000]
        if welcome_image_url and not welcome_image_url.startswith(("http://", "https://")):
            raise ValueError("La imagen de bienvenida debe ser una URL http:// o https://")
        welcome_color = str(body.get("welcome_color") or "#E91E63").strip().upper()
        if not re.fullmatch(r"#[0-9A-F]{6}", welcome_color):
            raise ValueError("El color de bienvenida debe tener formato #RRGGBB")
        farewell_mode = str(body.get('farewell_mode') or 'embed').strip().lower()
        if farewell_mode not in {'embed', 'text'}:
            raise ValueError('El formato de despedida no es válido')
        farewell_title = str(body.get('farewell_title') or 'Adiós, {user}').strip()[:256]
        farewell_message = str(body.get('farewell_message') or 'Esperamos verte de nuevo pronto.').strip()[:2000]
        farewell_image_url = str(body.get('farewell_image_url') or '').strip()[:1000]
        if farewell_image_url and not farewell_image_url.startswith(('http://', 'https://')):
            raise ValueError('La imagen de despedida debe ser una URL http:// o https://')
        farewell_color = str(body.get('farewell_color') or '#5865F2').strip().upper()
        if not re.fullmatch(r'#[0-9A-F]{6}', farewell_color):
            raise ValueError('El color de despedida debe tener formato #RRGGBB')
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    name = str(body.get("default_name") or "Sala de {owner}").strip()[:100] or "Sala de {owner}"
    try:
        limit = max(0, min(99, int(body.get("default_limit") or 0)))
    except (TypeError, ValueError):
        return jsonify({"error": "El límite debe ser un número entre 0 y 99"}), 400
    privacy = str(body.get("default_privacy") or "public")
    if privacy not in YURI_PRIVACIES:
        return jsonify({"error": "Privacidad no válida"}), 400
    level_body = body.get("level_config") or {}
    def bounded_int(key, default, low, high):
        try:
            return max(low, min(high, int(level_body.get(key, default))))
        except (TypeError, ValueError):
            raise ValueError(f"{key} debe ser un número entre {low} y {high}")
    try:
        message_min = bounded_int("message_xp_min", 15, 0, 10000)
        message_max = bounded_int("message_xp_max", 25, 0, 10000)
        voice_min = bounded_int("voice_xp_min", 10, 0, 10000)
        voice_max = bounded_int("voice_xp_max", 20, 0, 10000)
        message_cooldown = bounded_int("message_cooldown", 60, 0, 86400)
        voice_interval = bounded_int("voice_interval", 60, 10, 86400)
        min_message_length = bounded_int("min_message_length", 3, 0, 1000)
        if message_min > message_max or voice_min > voice_max:
            raise ValueError("El mínimo de XP no puede superar al máximo")
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    levelup_message = str(level_body.get("levelup_message") or "✨ {user} subió al nivel **{level}**.").strip()[:500]
    run_async(_execute(
        """INSERT INTO yumi_voice_config (guild_id, creator_channel_id, category_id, default_name, default_limit,
               default_privacy, panel_enabled, welcome_channel_id, farewell_channel_id, welcome_mode,
               welcome_title, welcome_message, welcome_image_url, welcome_color, farewell_mode, farewell_title, farewell_message, farewell_image_url, farewell_color, levelup_channel_id, updated_at)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,NOW())
           ON CONFLICT (guild_id) DO UPDATE SET creator_channel_id=EXCLUDED.creator_channel_id,
               category_id=EXCLUDED.category_id, default_name=EXCLUDED.default_name,
               default_limit=EXCLUDED.default_limit, default_privacy=EXCLUDED.default_privacy,
               panel_enabled=EXCLUDED.panel_enabled, welcome_channel_id=EXCLUDED.welcome_channel_id,
               farewell_channel_id=EXCLUDED.farewell_channel_id, welcome_mode=EXCLUDED.welcome_mode,
               welcome_title=EXCLUDED.welcome_title, welcome_message=EXCLUDED.welcome_message,
               welcome_image_url=EXCLUDED.welcome_image_url, welcome_color=EXCLUDED.welcome_color,
               farewell_mode=EXCLUDED.farewell_mode, farewell_title=EXCLUDED.farewell_title,
               farewell_message=EXCLUDED.farewell_message, farewell_image_url=EXCLUDED.farewell_image_url,
               farewell_color=EXCLUDED.farewell_color, levelup_channel_id=EXCLUDED.levelup_channel_id, updated_at=NOW()""",
        guild_id, creator, category, name, limit, privacy, bool(body.get("panel_enabled", True)),
        welcome, farewell, welcome_mode, welcome_title, welcome_message, welcome_image_url, welcome_color,
        farewell_mode, farewell_title, farewell_message, farewell_image_url, farewell_color, levelup,
    ))
    run_async(_execute(
        """INSERT INTO yumi_level_config
           (guild_id, messages_enabled, voice_enabled, message_xp_min, message_xp_max,
            message_cooldown, voice_xp_min, voice_xp_max, voice_interval, min_message_length,
            no_solo_voice, ignore_deafened, levelup_message, mention_user, stack_rewards, updated_at)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,NOW())
           ON CONFLICT (guild_id) DO UPDATE SET messages_enabled=EXCLUDED.messages_enabled,
            voice_enabled=EXCLUDED.voice_enabled, message_xp_min=EXCLUDED.message_xp_min,
            message_xp_max=EXCLUDED.message_xp_max, message_cooldown=EXCLUDED.message_cooldown,
            voice_xp_min=EXCLUDED.voice_xp_min, voice_xp_max=EXCLUDED.voice_xp_max,
            voice_interval=EXCLUDED.voice_interval, min_message_length=EXCLUDED.min_message_length,
            no_solo_voice=EXCLUDED.no_solo_voice, ignore_deafened=EXCLUDED.ignore_deafened,
            levelup_message=EXCLUDED.levelup_message, mention_user=EXCLUDED.mention_user,
            stack_rewards=EXCLUDED.stack_rewards, updated_at=NOW()""",
        guild_id, bool(level_body.get("messages_enabled", True)), bool(level_body.get("voice_enabled", True)),
        message_min, message_max, message_cooldown, voice_min, voice_max, voice_interval,
        min_message_length, bool(level_body.get("no_solo_voice", True)), bool(level_body.get("ignore_deafened", True)),
        levelup_message, bool(level_body.get("mention_user", True)), bool(level_body.get("stack_rewards", True)),
    ))
    saved = run_async(_fetchrow("SELECT * FROM yumi_level_config WHERE guild_id=$1", guild_id))
    return jsonify({"ok": True, "level_config": dict(saved) if saved else {}})


@app.post("/api/yuri/<int:guild_id>/test/<kind>")
@require_auth
def test_yuri_social(guild_id, kind):
    if kind not in {"welcome", "farewell"}:
        return jsonify({"error": "Tipo de prueba no válido"}), 400
    config = run_async(_fetchrow("SELECT * FROM yumi_voice_config WHERE guild_id=$1", guild_id))
    if not config:
        return jsonify({"error": "Guarda primero la configuración de Yuri"}), 400
    channel_key = "welcome_channel_id" if kind == "welcome" else "farewell_channel_id"
    channel_id = config[channel_key]
    if not channel_id:
        return jsonify({"error": "Selecciona primero el canal correspondiente"}), 400
    user = flask_session.get("discord_user") or {}
    username = str(user.get("username") or "Usuario")[:80]
    mention = f"<@{user.get('id')}>" if str(user.get("id", "")).isdigit() else username
    prefix = "welcome" if kind == "welcome" else "farewell"
    values = {"user": username, "username": username, "server": "este servidor", "member_count": "—", "mention": mention}
    def render(value):
        result = str(value or "")
        for key, val in values.items(): result = result.replace("{" + key + "}", val)
        return result
    mode = str(config[f"{prefix}_mode"] or "embed")
    title = render(config[f"{prefix}_title"])
    message = render(config[f"{prefix}_message"])
    image = str(config[f"{prefix}_image_url"] or "")
    if mode == "text":
        content = f"{mention} {message}".strip() + (f"\n{image}" if image else "")
        payload = {"content": content[:2000], "allowed_mentions": {"users": [str(user.get("id"))] if str(user.get("id", "")).isdigit() else []}}
    else:
        color = int(str(config[f"{prefix}_color"] or "#5865F2").lstrip("#"), 16)
        embed = {"title": title[:256], "description": message[:4096], "color": color}
        if image: embed["image"] = {"url": image}
        payload = {"content": mention, "embeds": [embed], "allowed_mentions": {"users": [str(user.get("id"))] if str(user.get("id", "")).isdigit() else []}}
    try:
        run_async(_discord_request("POST", f"https://discord.com/api/v10/channels/{int(channel_id)}/messages", payload))
    except (RuntimeError, ValueError) as error:
        return jsonify({"error": str(error)}), 502
    return jsonify({"ok": True, "message": "Prueba enviada al canal configurado"})


@app.get("/api/yuri/<int:guild_id>/rewards")
@require_auth
def get_yuri_rewards(guild_id):
    rows = run_async(_fetch(
        "SELECT level, role_id::text AS role_id, announce FROM yumi_level_rewards WHERE guild_id=$1 ORDER BY level", guild_id))
    return jsonify([dict(r) for r in rows])


@app.post("/api/yuri/<int:guild_id>/rewards")
@require_auth
def save_yuri_reward(guild_id):
    body = request.get_json(force=True) or {}
    try:
        level = int(body.get("level"))
        if not 1 <= level <= 500:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"error": "El nivel debe estar entre 1 y 500"}), 400
    role_id = str(body.get("role_id") or "").strip()
    try:
        valid_roles = run_async(_guild_assignable_role_ids(guild_id))
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    if role_id not in valid_roles:
        return jsonify({"error": "Ese rol no pertenece al servidor o es administrado"}), 400
    run_async(_execute(
        """INSERT INTO yumi_level_rewards (guild_id, level, role_id, announce) VALUES ($1,$2,$3,$4)
           ON CONFLICT (guild_id, level) DO UPDATE SET role_id=EXCLUDED.role_id, announce=EXCLUDED.announce""",
        guild_id, level, int(role_id), bool(body.get("announce", True))))
    return jsonify({"ok": True})


@app.delete("/api/yuri/<int:guild_id>/rewards/<int:level>")
@require_auth
def delete_yuri_reward(guild_id, level):
    run_async(_execute("DELETE FROM yumi_level_rewards WHERE guild_id=$1 AND level=$2", guild_id, level))
    return jsonify({"ok": True})


YURI_METRICS = {"level", "xp", "streak", "voice_hours", "reactions"}


@app.get("/api/yuri/<int:guild_id>/extras")
@require_auth
def get_yuri_extras(guild_id):
    streaks = run_async(_fetch("SELECT days, xp, role_id::text AS role_id FROM yumi_streak_rewards WHERE guild_id=$1 ORDER BY days", guild_id))
    achievements = run_async(_fetch("SELECT id, name, metric, goal, role_id::text AS role_id FROM yumi_achievements WHERE guild_id=$1 ORDER BY id", guild_id))
    weekly = run_async(_fetchrow("SELECT enabled, channel_id::text AS channel_id, role_id::text AS role_id FROM yumi_weekly_config WHERE guild_id=$1", guild_id))
    return jsonify({"streaks": [dict(r) for r in streaks], "achievements": [dict(r) for r in achievements],
                    "weekly": dict(weekly) if weekly else {}})


@app.post("/api/yuri/<int:guild_id>/extras")
@require_auth
def save_yuri_extra(guild_id):
    body = request.get_json(force=True) or {}
    kind = body.get("type")
    try:
        role = str(body.get("role_id") or "")
        if role and role not in run_async(_guild_assignable_role_ids(guild_id)):
            return jsonify({"error": "Ese rol no pertenece al servidor o es administrado"}), 400
        role = int(role) if role else None
        if kind == "streak":
            days, xp = int(body.get("days") or 0), int(body.get("xp") or 0)
            if not 1 <= days <= 3650 or not 0 <= xp <= 100000 or not (role or xp):
                raise ValueError("Indica los días y un rol o una cantidad de XP")
            run_async(_execute("""INSERT INTO yumi_streak_rewards (guild_id, days, role_id, xp) VALUES ($1,$2,$3,$4)
                ON CONFLICT (guild_id, days) DO UPDATE SET role_id=EXCLUDED.role_id, xp=EXCLUDED.xp""", guild_id, days, role, xp))
        elif kind == "achievement":
            name, metric, goal = str(body.get("name") or "").strip()[:24], body.get("metric"), int(body.get("goal") or 0)
            if not name or metric not in YURI_METRICS or not 1 <= goal <= 100000000:
                raise ValueError("Completa el nombre, el tipo y una meta válida")
            count = run_async(_fetchrow("SELECT COUNT(*) AS n FROM yumi_achievements WHERE guild_id=$1", guild_id))
            if count["n"] >= 25:
                raise ValueError("Máximo 25 logros por servidor")
            run_async(_execute("INSERT INTO yumi_achievements (guild_id, name, metric, goal, role_id) VALUES ($1,$2,$3,$4,$5)",
                               guild_id, name, metric, goal, role))
        elif kind == "weekly":
            channel = _yuri_opt_int(body.get("channel_id"), "ranking semanal", {0, 5}, run_async(_yuri_guild_channels(guild_id)))
            enabled = bool(body.get("enabled"))
            if enabled and not channel:
                raise ValueError("Elige un canal para el ranking semanal")
            run_async(_execute("""INSERT INTO yumi_weekly_config (guild_id, enabled, channel_id, role_id) VALUES ($1,$2,$3,$4)
                ON CONFLICT (guild_id) DO UPDATE SET enabled=EXCLUDED.enabled, channel_id=EXCLUDED.channel_id, role_id=EXCLUDED.role_id""",
                               guild_id, enabled, channel, role))
        else:
            raise ValueError("Tipo no válido")
    except (TypeError, ValueError) as error:
        return jsonify({"error": str(error)}), 400
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    return jsonify({"ok": True})


@app.delete("/api/yuri/<int:guild_id>/extras/<kind>/<int:key>")
@require_auth
def delete_yuri_extra(guild_id, kind, key):
    query = {"streak": "DELETE FROM yumi_streak_rewards WHERE guild_id=$1 AND days=$2",
             "achievement": "DELETE FROM yumi_achievements WHERE guild_id=$1 AND id=$2"}.get(kind)
    if not query:
        return jsonify({"error": "Tipo no válido"}), 400
    run_async(_execute(query, guild_id, key))
    return jsonify({"ok": True})


@app.get("/api/yuri/<int:guild_id>/excluded")
@require_auth
def get_yuri_excluded(guild_id):
    rows = run_async(_fetch(
        "SELECT channel_id::text AS channel_id FROM yumi_excluded_channels WHERE guild_id=$1", guild_id))
    return jsonify({"excluded_channel_ids": [r["channel_id"] for r in rows]})


@app.post("/api/yuri/<int:guild_id>/excluded")
@require_auth
def save_yuri_excluded(guild_id):
    body = request.get_json(force=True) or {}
    raw = body.get("excluded_channel_ids", [])
    if not isinstance(raw, list):
        return jsonify({"error": "Lista no válida"}), 400
    try:
        channels = run_async(_yuri_guild_channels(guild_id))
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 502
    try:
        values = [_yuri_opt_int(c, "XP", {0, 5, 2, 4}, channels) for c in raw]
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    run_async(_execute("DELETE FROM yumi_excluded_channels WHERE guild_id=$1", guild_id))
    values = [v for v in values if v]
    if values:
        run_async(_execute(
            "INSERT INTO yumi_excluded_channels (guild_id, channel_id) SELECT $1, UNNEST($2::bigint[]) ON CONFLICT DO NOTHING",
            guild_id, values))
    return jsonify({"ok": True})



# ── Healthcheck ───────────────────────────────────────────────────────────────
@app.get("/health")
def health():
    try:
        _ensure_initialized()
        run_async(_fetchval("SELECT 1"))
        return jsonify({"status": "ok", "database": "ok"}), 200
    except Exception as error:
        app.logger.warning("Healthcheck sin conexión: %s", error)
        return jsonify({"status": "degraded", "database": "unavailable"}), 503


# ── Frontend ──────────────────────────────────────────────────────────────────
@app.get("/")
def serve_dashboard():
    return send_from_directory("dashboard_static", "index.html")
