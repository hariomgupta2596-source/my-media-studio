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

from werkzeug.security import check_password_hash, generate_password_hash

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
    "accent_theme": "emerald",
}

ALLOWED_THEMES = {"emerald", "indigo", "cyan", "amber", "pink_blue", "indigo_cyan", "emerald_teal", "amber_rose"}
ALLOWED_ASPECTS = {"vertical_blur", "vertical", "original"}
ALLOWED_QUALITIES = {"best", "1080", "720", "480", "360", "mp3"}
ALLOWED_LANGS = {"auto", "en", "hi", "es", "fr"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RESET_TOKEN_TTL_SECONDS = 3600  # 1 hour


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
                provider TEXT NOT NULL DEFAULT 'email',
                password_hash TEXT DEFAULT '',
                email_verified INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                last_login_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS password_resets (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                expires_at REAL NOT NULL,
                used INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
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
                accent_theme TEXT NOT NULL DEFAULT 'emerald',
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
        # Safe migrations for pre-existing studio.db files
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "password_hash" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN password_hash TEXT DEFAULT ''")
        if "email_verified" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0")


def is_google_oauth_configured():
    return bool(
        (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
        and (os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()
    )


def get_google_client_id():
    return (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()


def get_google_client_secret():
    return (os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()


def is_github_oauth_configured():
    return bool(
        (os.environ.get("GITHUB_CLIENT_ID") or "").strip()
        and (os.environ.get("GITHUB_CLIENT_SECRET") or "").strip()
    )


def get_github_client_id():
    return (os.environ.get("GITHUB_CLIENT_ID") or "").strip()


def get_github_client_secret():
    return (os.environ.get("GITHUB_CLIENT_SECRET") or "").strip()


def build_github_auth_url(redirect_uri, state):
    params = {
        "client_id": get_github_client_id(),
        "redirect_uri": redirect_uri,
        "scope": "read:user user:email",
        "state": state,
        "allow_signup": "true",
    }
    return "https://github.com/login/oauth/authorize?" + urllib.parse.urlencode(params)


def exchange_github_code(code, redirect_uri):
    """Exchange GitHub OAuth code for an access token and fetch verified user profile."""
    tok_resp = requests.post(
        "https://github.com/login/oauth/access_token",
        headers={"Accept": "application/json"},
        data={
            "client_id": get_github_client_id(),
            "client_secret": get_github_client_secret(),
            "code": code,
            "redirect_uri": redirect_uri,
        },
        timeout=15,
    )
    if tok_resp.status_code != 200:
        raise ValueError(f"GitHub token exchange failed ({tok_resp.status_code}).")
    tok_data = tok_resp.json()
    access_token = tok_data.get("access_token")
    if not access_token:
        raise ValueError(tok_data.get("error_description") or "GitHub did not return an access token.")

    auth_headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
    }
    user_resp = requests.get("https://api.github.com/user", headers=auth_headers, timeout=15)
    if user_resp.status_code != 200:
        raise ValueError("Could not read your GitHub profile.")
    u = user_resp.json()

    email = (u.get("email") or "").strip().lower()
    email_verified = False
    emails_resp = requests.get("https://api.github.com/user/emails", headers=auth_headers, timeout=15)
    if emails_resp.status_code == 200:
        emails = emails_resp.json() or []
        primary = next((e for e in emails if e.get("primary") and e.get("verified")), None)
        verified_any = next((e for e in emails if e.get("verified")), None)
        chosen = primary or verified_any
        if chosen and chosen.get("email"):
            email = chosen["email"].strip().lower()
            email_verified = True
    if not email:
        raise ValueError("GitHub account did not expose a verified email address.")

    return {
        "id": f"github_{u.get('id')}",
        "email": email,
        "name": (u.get("name") or u.get("login") or email.split("@")[0]).strip()[:80],
        "picture": (u.get("avatar_url") or "").strip(),
        "provider": "github",
        "email_verified": email_verified,
    }


def is_smtp_configured():
    return bool((os.environ.get("SMTP_HOST") or "").strip() and (os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER") or "").strip())


def send_password_reset_email(to_email, reset_url):
    import smtplib
    from email.message import EmailMessage

    host = (os.environ.get("SMTP_HOST") or "").strip()
    port = int(os.environ.get("SMTP_PORT") or "587")
    user = (os.environ.get("SMTP_USER") or "").strip()
    password = os.environ.get("SMTP_PASS") or ""
    sender = (os.environ.get("SMTP_FROM") or user).strip()

    msg = EmailMessage()
    msg["Subject"] = "Reset your My Media Studio password"
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(
        "You requested a password reset for My Media Studio.\n\n"
        f"Reset link (expires in 1 hour):\n{reset_url}\n\n"
        "If you did not request this, you can safely ignore this email."
    )
    with smtplib.SMTP(host, port, timeout=15) as server:
        if port != 25:
            server.starttls()
        if user and password:
            server.login(user, password)
        server.send_message(msg)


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
    allowed_providers = ("google", "github", "email", "local")
    provider = profile.get("provider") if profile.get("provider") in allowed_providers else "local"
    email_verified = 1 if profile.get("email_verified") or provider == "google" else 0
    uid = profile.get("id") or f"{provider}_{hashlib.sha256(email.encode('utf-8')).hexdigest()[:16]}"

    with closing(_connect()) as conn, conn:
        existing = conn.execute("SELECT id, picture, email_verified FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            uid = existing["id"]
            final_pic = picture or (existing["picture"] or "")
            final_verified = 1 if (existing["email_verified"] or email_verified) else 0
            conn.execute(
                "UPDATE users SET name = ?, picture = ?, provider = ?, email_verified = ?, last_login_at = ? WHERE id = ?",
                (name, final_pic, provider, final_verified, now, uid),
            )
        else:
            conn.execute(
                "INSERT INTO users (id, email, name, picture, provider, email_verified, created_at, last_login_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (uid, email, name, picture, provider, email_verified, now, now),
            )
        conn.execute(
            "INSERT OR IGNORE INTO user_settings (user_id, updated_at) VALUES (?, ?)",
            (uid, now),
        )
    return get_user(uid)


def register_email_user(name, email, password):
    """Create a new email/password account with scrypt password hashing."""
    clean_email = (email or "").lower().strip()
    if not EMAIL_RE.fullmatch(clean_email):
        raise ValueError("Please enter a valid email address.")
    clean_name = (name or clean_email.split("@")[0]).strip()[:80]
    if not clean_name:
        raise ValueError("Please enter your name.")
    if not password or len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if len(password) > 128:
        raise ValueError("Password must be 128 characters or fewer.")

    now = time.time()
    pw_hash = generate_password_hash(password, method="scrypt")
    uid = f"email_{secrets.token_hex(8)}"

    with closing(_connect()) as conn, conn:
        existing = conn.execute("SELECT id, password_hash, provider FROM users WHERE email = ?", (clean_email,)).fetchone()
        if existing:
            if existing["password_hash"]:
                raise ValueError("An account with this email already exists. Please sign in instead.")
            # Allow adding a password to an existing local/OAuth-only account? No, prevent account takeover via signup!
            raise ValueError(
                f"An account with this email already exists (linked via {existing['provider']}). Sign in with {existing['provider'].title()} or use Forgot Password."
            )
        conn.execute(
            "INSERT INTO users (id, email, name, picture, provider, password_hash, email_verified, created_at, last_login_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (uid, clean_email, clean_name, "", "email", pw_hash, 0, now, now),
        )
        conn.execute(
            "INSERT OR IGNORE INTO user_settings (user_id, updated_at) VALUES (?, ?)",
            (uid, now),
        )
    return get_user(uid)


def authenticate_email_user(email, password):
    """Verify email and password, returning the user dict or raising ValueError."""
    clean_email = (email or "").lower().strip()
    if not EMAIL_RE.fullmatch(clean_email) or not password:
        raise ValueError("Please enter both your email address and password.")
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
        if not row:
            raise ValueError("Invalid email or password.")
        stored_hash = row["password_hash"] or ""
        if not stored_hash:
            prov = (row["provider"] or "OAuth").title()
            raise ValueError(f"This account uses {prov} Sign-In and has no password set yet. Use {prov} or click Forgot password?.")
        if not check_password_hash(stored_hash, password):
            raise ValueError("Invalid email or password.")
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (time.time(), row["id"]))
        uid = row["id"]
    return get_user(uid)


def change_user_password(user_id, current_password, new_password):
    if not new_password or len(new_password) < 8:
        raise ValueError("New password must be at least 8 characters long.")
    if len(new_password) > 128:
        raise ValueError("New password must be 128 characters or fewer.")
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise ValueError("Account not found.")
        stored_hash = row["password_hash"] or ""
        if stored_hash:
            if not current_password or not check_password_hash(stored_hash, current_password):
                raise ValueError("Current password is incorrect.")
        new_hash = generate_password_hash(new_password, method="scrypt")
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user_id))


def _hash_reset_token(raw_token):
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_password_reset(email):
    """Create a 1-hour single-use password reset token if the account exists.

    Returns (raw_token, user_email) or (None, None) when email is not registered.
    """
    clean_email = (email or "").lower().strip()
    if not EMAIL_RE.fullmatch(clean_email):
        raise ValueError("Please enter a valid email address.")
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT id, email FROM users WHERE email = ?", (clean_email,)).fetchone()
        if not row:
            return None, None
        now = time.time()
        conn.execute("DELETE FROM password_resets WHERE user_id = ? OR expires_at < ?", (row["id"], now))
        raw_token = secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO password_resets (token_hash, user_id, expires_at, used, created_at) VALUES (?, ?, ?, 0, ?)",
            (_hash_reset_token(raw_token), row["id"], now + RESET_TOKEN_TTL_SECONDS, now),
        )
        return raw_token, row["email"]


def is_valid_reset_token(raw_token):
    if not raw_token or len(raw_token) < 20:
        return False
    token_hash = _hash_reset_token(raw_token)
    with closing(_connect()) as conn, conn:
        row = conn.execute(
            "SELECT expires_at, used FROM password_resets WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
    return bool(row and not row["used"] and row["expires_at"] > time.time())


def reset_password_with_token(raw_token, new_password):
    if not new_password or len(new_password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if len(new_password) > 128:
        raise ValueError("Password must be 128 characters or fewer.")
    token_hash = _hash_reset_token(raw_token or "")
    now = time.time()
    with closing(_connect()) as conn, conn:
        row = conn.execute(
            "SELECT user_id, expires_at, used FROM password_resets WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if not row or row["used"] or row["expires_at"] <= now:
            raise ValueError("This reset link is invalid or has expired. Please request a new one.")
        new_hash = generate_password_hash(new_password, method="scrypt")
        conn.execute("UPDATE users SET password_hash = ?, last_login_at = ? WHERE id = ?", (new_hash, now, row["user_id"]))
        conn.execute("UPDATE password_resets SET used = 1 WHERE token_hash = ?", (token_hash,))
        uid = row["user_id"]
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
        "has_password": bool(row["password_hash"]),
        "email_verified": bool(row["email_verified"]),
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
