"""Lightweight REST client for Appwrite TablesDB (server-side API key auth).

Uses only `requests` so Vercel containers stay lean with zero extra SDK bloat.
Falls back cleanly to SQLite in `auth_store.py` when Appwrite env vars are absent.
"""

import hashlib
import json
import os
import re

import requests

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,35}$")
_SESSION = requests.Session()
_TIMEOUT = 12


class AppwriteError(RuntimeError):
    """Structured error raised on non-2xx Appwrite REST responses."""

    def __init__(self, message, status_code=0, error_type=""):
        super().__init__(message)
        self.status_code = status_code
        self.error_type = error_type


def get_config():
    endpoint = (os.environ.get("APPWRITE_ENDPOINT") or "").strip().rstrip("/")
    project_id = (os.environ.get("APPWRITE_PROJECT_ID") or "").strip()
    api_key = (os.environ.get("APPWRITE_API_KEY") or "").strip()
    database_id = (os.environ.get("APPWRITE_DATABASE_ID") or "studio").strip() or "studio"
    return endpoint, project_id, api_key, database_id


def is_configured():
    endpoint, project_id, api_key, _ = get_config()
    return bool(endpoint and project_id and api_key)


def row_id(raw_id):
    """Normalize any identifier into a valid Appwrite row $id (max 36 chars)."""
    text = str(raw_id or "").strip()
    if _SAFE_ID_RE.fullmatch(text):
        return text
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:28]
    return f"id_{digest}"


def q_equal(attribute, value):
    values = value if isinstance(value, list) else [value]
    return json.dumps({"method": "equal", "attribute": attribute, "values": values})


def q_less_than(attribute, value):
    return json.dumps({"method": "lessThan", "attribute": attribute, "values": [value]})


def q_limit(n):
    return json.dumps({"method": "limit", "values": [int(n)]})


def q_offset(n):
    return json.dumps({"method": "offset", "values": [int(n)]})


def _table_url(table, rid=None):
    endpoint, _, _, database_id = get_config()
    base = f"{endpoint}/tablesdb/{database_id}/tables/{table}/rows"
    return f"{base}/{rid}" if rid is not None else base


def _headers():
    _, project_id, api_key, _ = get_config()
    return {
        "X-Appwrite-Project": project_id,
        "X-Appwrite-Key": api_key,
        "Content-Type": "application/json",
    }


def _request(method, url, *, params=None, payload=None, allow_404=False):
    try:
        resp = _SESSION.request(
            method,
            url,
            headers=_headers(),
            params=params,
            json=payload,
            timeout=_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise AppwriteError(f"Could not reach Appwrite database: {exc}") from exc

    if allow_404 and resp.status_code == 404:
        return None
    if resp.status_code == 204 or not resp.content:
        return {}
    if 200 <= resp.status_code < 300:
        return resp.json()

    err_msg = f"Appwrite HTTP {resp.status_code}"
    err_type = ""
    try:
        body = resp.json()
        err_msg = body.get("message") or err_msg
        err_type = body.get("type") or ""
    except ValueError:
        pass
    raise AppwriteError(err_msg, status_code=resp.status_code, error_type=err_type)


def get_row(table, rid):
    return _request("GET", _table_url(table, row_id(rid)), allow_404=True)


def list_rows(table, queries=None, limit=100):
    params = []
    q_list = list(queries or [])
    if limit is not None and not any('"limit"' in q for q in q_list):
        q_list.append(q_limit(limit))
    for q in q_list:
        params.append(("queries[]", q))
    data = _request("GET", _table_url(table), params=params)
    return data.get("rows", []) if isinstance(data, dict) else []


def create_row(table, rid, data):
    return _request(
        "POST",
        _table_url(table),
        payload={"rowId": row_id(rid), "data": data},
    )


def update_row(table, rid, data):
    return _request(
        "PATCH",
        _table_url(table, row_id(rid)),
        payload={"data": data},
    )


def upsert_row(table, rid, data):
    return _request(
        "PUT",
        _table_url(table, row_id(rid)),
        payload={"data": data},
    )


def delete_row(table, rid):
    res = _request("DELETE", _table_url(table, row_id(rid)), allow_404=True)
    return res is not None


def delete_matching(table, queries):
    """Delete all rows matching the given Appwrite query list."""
    while True:
        rows = list_rows(table, queries=queries, limit=50)
        if not rows:
            break
        for row in rows:
            rid = row.get("$id")
            if rid:
                delete_row(table, rid)
        if len(rows) < 50:
            break
