import base64
from contextlib import closing
import hashlib
import os
import re
import secrets
import sqlite3
import time
import urllib.parse

import requests
from cryptography.fernet import Fernet, InvalidToken

DATA_DIR = "/tmp/my_media_studio/data" if os.environ.get("VERCEL") else "data"
DB_PATH = os.path.join(DATA_DIR, "studio.db")
SECRET_KEY_PATH = os.path.join(DATA_DIR, ".secret.key")

DEFAULT_SETTINGS = {
    "default_aspect": "vertical_blur",
    "default_clip_length": 30,
    "default_model": "gemini-3.8-flash",
    "default_tts_voice": "en-US-AndrewNeural",
    "default_language": "auto",
    "default_caption_burn": False,
    "default_lufs": True,
    "default_quality": "best",
    "auto_scroll_results": True,
    "reduced_motion": False,
    "accent_theme": "pink_blue",
}

ALLOWED_THEMES = {"pink_blue", "indigo_cyan", "emerald_teal", "amber_rose"}
ALLOWED_ASPECTS = {"vertical_blur", "vertical", "original"}
ALLOWED_QUALITIES = {"best", "1080", "720", "480", "360", "mp3"}
ALLOWED_LANGS = {"auto", "en", "hi", "es", "fr"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def _get_fernet():
    """Return a Fernet cipher using STUDIO_ENCRYPTION_KEY or a local auto-generated key."""
    env_key = (os.environ.get("STUDIO_ENCRYPTION_KEY") or "").strip()
    if env_key:
        try:
            return Fernet(env_key.encode("utf-8"))
        except Exception:
            derived = base64.urlsafe_b64encode(hashlib.sha256(env_key.encode("utf-8")).digest())
            return Fernet(derived)
    _ensure_data_dir()
    if os.path.isfile(SECRET_KEY_PATH):
        with open(SECRET_KEY_PATH, "rb") as f:
            key = f.read().strip()
    else:
        key = Fernet.generate_key()
        with open(SECRET_KEY_PATH, "wb") as f:
            f.write(key)
    return Fernet(key)


def encrypt_secret(plaintext):
    text = (plaintext or "").strip()
    if not text:
        return ""
    return _get_fernet().encrypt(text.encode("utf-8")).decode("utf-8")


def decrypt_secret(token):
    if not token:
        return ""
    try:
        return _get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError):
        return ""


def _connect():
    _ensure_data_dir()
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with closing(_connect()) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                picture TEXT DEFAULT '',
                provider TEXT NOT NULL DEFAULT 'google',
                created_at REAL NOT NULL,
                last_login_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS user_settings (
                user_id TEXT PRIMARY KEY,
                default_aspect TEXT NOT NULL DEFAULT 'vertical_blur',
                default_clip_length INTEGER NOT NULL DEFAULT 30,
                default_model TEXT NOT NULL DEFAULT 'gemini-3.8-flash',
                default_tts_voice TEXT NOT NULL DEFAULT 'en-US-AndrewNeural',
                default_language TEXT NOT NULL DEFAULT 'auto',
                default_caption_burn INTEGER NOT NULL DEFAULT 0,
                default_lufs INTEGER NOT NULL DEFAULT 1,
                default_quality TEXT NOT NULL DEFAULT 'best',
                auto_scroll_results INTEGER NOT NULL DEFAULT 1,
                reduced_motion INTEGER NOT NULL DEFAULT 0,
                accent_theme TEXT NOT NULL DEFAULT 'pink_blue',
                gemini_api_key_enc TEXT DEFAULT '',
                updated_at REAL NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS user_outputs (
                job_id TEXT PRIMARY KEY,
                user_id TEXT,
                category TEXT DEFAULT '',
                title TEXT DEFAULT '',
                created_at REAL NOT NULL
            );
            """
        )


def is_google_oauth_configured():
    return bool(
        (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
        and (os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()
    )


def get_google_client_id():
    return (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()


def get_google_client_secret():
    return (os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()


def build_pkce_pair():
    """Return (code_verifier, code_challenge_s256)."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_google_auth_url(redirect_uri, state, code_challenge):
    params = {
        "client_id": get_google_client_id(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "access_type": "online",
        "prompt": "select_account",
    }
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)


def exchange_google_code(code, redirect_uri, code_verifier):
    """Exchange OAuth code for tokens and verify the OIDC ID token cryptographically."""
    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": code,
            "client_id": get_google_client_id(),
            "client_secret": get_google_client_secret(),
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": code_verifier,
        },
        timeout=15,
    )
    if resp.status_code != 200:
        raise ValueError(f"Google token exchange failed ({resp.status_code}).")
    token_data = resp.json()
    raw_id_token = token_data.get("id_token")
    if not raw_id_token:
        raise ValueError("Google did not return an ID token.")

    from google.auth.transport import requests as g_requests
    from google.oauth2 import id_token as g_id_token

    claims = g_id_token.verify_oauth2_token(
        raw_id_token,
        g_requests.Request(),
        audience=get_google_client_id(),
    )
    if not claims.get("sub") or not claims.get("email"):
        raise ValueError("Google account profile was missing required identity fields.")
    if not claims.get("email_verified", False):
        raise ValueError("Google email address is not verified.")

    return {
        "id": f"google_{claims['sub']}",
        "email": claims["email"].lower().strip(),
        "name": (claims.get("name") or claims["email"].split("@")[0]).strip()[:80],
        "picture": (claims.get("picture") or "").strip(),
        "provider": "google",
    }


def upsert_user(profile):
    """Insert or update a user profile and ensure default settings exist."""
    now = time.time()
    email = (profile.get("email") or "").lower().strip()
    if not EMAIL_RE.fullmatch(email):
        raise ValueError("Please provide a valid email address.")
    name = (profile.get("name") or email.split("@")[0]).strip()[:80]
    picture = (profile.get("picture") or "").strip()[:500]
    provider = profile.get("provider") if profile.get("provider") in ("google", "local") else "local"
    uid = profile.get("id") or f"local_{hashlib.sha256(email.encode('utf-8')).hexdigest()[:16]}"

    with closing(_connect()) as conn, conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            uid = existing["id"]
            conn.execute(
                "UPDATE users SET name = ?, picture = ?, provider = ?, last_login_at = ? WHERE id = ?",
                (name, picture or "", provider, now, uid),
            )
        else:
            conn.execute(
                "INSERT INTO users (id, email, name, picture, provider, created_at, last_login_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (uid, email, name, picture, provider, now, now),
            )
        conn.execute(
            "INSERT OR IGNORE INTO user_settings (user_id, updated_at) VALUES (?, ?)",
            (uid, now),
        )
    return get_user(uid)


def get_user(user_id):
    if not user_id:
        return None
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "picture": row["picture"] or "",
        "provider": row["provider"],
        "created_at": row["created_at"],
        "last_login_at": row["last_login_at"],
    }


def update_user_profile(user_id, name):
    clean = (name or "").strip()[:80]
    if not clean:
        raise ValueError("Display name cannot be empty.")
    with closing(_connect()) as conn, conn:
        conn.execute("UPDATE users SET name = ? WHERE id = ?", (clean, user_id))
    return get_user(user_id)


def get_user_settings(user_id):
    if not user_id:
        return dict(DEFAULT_SETTINGS)
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        return dict(DEFAULT_SETTINGS)
    return {
        "default_aspect": row["default_aspect"],
        "default_clip_length": int(row["default_clip_length"]),
        "default_model": row["default_model"],
        "default_tts_voice": row["default_tts_voice"],
        "default_language": row["default_language"],
        "default_caption_burn": bool(row["default_caption_burn"]),
        "default_lufs": bool(row["default_lufs"]),
        "default_quality": row["default_quality"],
        "auto_scroll_results": bool(row["auto_scroll_results"]),
        "reduced_motion": bool(row["reduced_motion"]),
        "accent_theme": row["accent_theme"],
    }


def update_user_settings(user_id, payload):
    cur = get_user_settings(user_id)
    aspect = str(payload.get("default_aspect", cur["default_aspect"])).strip()
    if aspect not in ALLOWED_ASPECTS:
        aspect = cur["default_aspect"]

    try:
        clip_len = int(payload.get("default_clip_length", cur["default_clip_length"]))
        if clip_len not in (15, 30, 60):
            clip_len = cur["default_clip_length"]
    except (TypeError, ValueError):
        clip_len = cur["default_clip_length"]

    model = str(payload.get("default_model", cur["default_model"])).strip()[:80] or cur["default_model"]
    tts_voice = str(payload.get("default_tts_voice", cur["default_tts_voice"])).strip()[:80] or cur["default_tts_voice"]
    lang = str(payload.get("default_language", cur["default_language"])).strip()
    if lang not in ALLOWED_LANGS:
        lang = cur["default_language"]

    quality = str(payload.get("default_quality", cur["default_quality"])).strip()
    if quality not in ALLOWED_QUALITIES:
        quality = cur["default_quality"]

    theme = str(payload.get("accent_theme", cur["accent_theme"])).strip()
    if theme not in ALLOWED_THEMES:
        theme = cur["accent_theme"]

    def _to_bool(key):
        val = payload.get(key, cur[key])
        if isinstance(val, bool):
            return val
        return str(val).lower() in ("1", "true", "on", "yes")

    now = time.time()
    with closing(_connect()) as conn, conn:
        conn.execute(
            """
            INSERT INTO user_settings (
                user_id, default_aspect, default_clip_length, default_model,
                default_tts_voice, default_language, default_caption_burn,
                default_lufs, default_quality, auto_scroll_results,
                reduced_motion, accent_theme, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                default_aspect=excluded.default_aspect,
                default_clip_length=excluded.default_clip_length,
                default_model=excluded.default_model,
                default_tts_voice=excluded.default_tts_voice,
                default_language=excluded.default_language,
                default_caption_burn=excluded.default_caption_burn,
                default_lufs=excluded.default_lufs,
                default_quality=excluded.default_quality,
                auto_scroll_results=excluded.auto_scroll_results,
                reduced_motion=excluded.reduced_motion,
                accent_theme=excluded.accent_theme,
                updated_at=excluded.updated_at
            """,
            (
                user_id, aspect, clip_len, model, tts_voice, lang,
                int(_to_bool("default_caption_burn")),
                int(_to_bool("default_lufs")),
                quality,
                int(_to_bool("auto_scroll_results")),
                int(_to_bool("reduced_motion")),
                theme, now,
            ),
        )
    return get_user_settings(user_id)


def save_user_gemini_key(user_id, api_key):
    enc = encrypt_secret(api_key)
    with closing(_connect()) as conn, conn:
        conn.execute(
            "UPDATE user_settings SET gemini_api_key_enc = ?, updated_at = ? WHERE user_id = ?",
            (enc, time.time(), user_id),
        )


def get_user_gemini_key(user_id):
    if not user_id:
        return ""
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT gemini_api_key_enc FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
    if not row or not row["gemini_api_key_enc"]:
        return ""
    return decrypt_secret(row["gemini_api_key_enc"])


def delete_user_account(user_id):
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM user_outputs WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


def record_user_output(job_id, user_id, category="", title=""):
    with closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT OR REPLACE INTO user_outputs (job_id, user_id, category, title, created_at) VALUES (?, ?, ?, ?, ?)",
            (job_id, user_id, category, title, time.time()),
        )


def get_user_output_ids(user_id):
    with closing(_connect()) as conn, conn:
        rows = conn.execute("SELECT job_id FROM user_outputs WHERE user_id = ?", (user_id,)).fetchall()
    return {r["job_id"] for r in rows}
