import base64
import json
import os
import threading
import time
import zlib
from pathlib import Path

import niquests
from tinydb import Query, TinyDB

from scrap_movies.utils import log

DB_PATH = Path(__file__).resolve().parent.parent / "db.json"
# seconds a cached response stays valid, export CACHE_TTL=0 to turn the cache off
TTL = int(os.environ.get("CACHE_TTL", 3600))

# shortcut: TinyDB rewrites the whole file on every write and is not safe for several
# processes (CLI + web at once), use a real database if either one starts to hurt
_lock = threading.Lock()
_db: TinyDB | None = None


def _open() -> TinyDB:
    global _db
    if _db is None:
        _db = TinyDB(DB_PATH)
    return _db


def _key(url: str, params: dict | None) -> str:
    return f"{url}?{sorted((params or {}).items())}"


def _failed(action: str, error: Exception) -> None:
    log.error(f"cache {action} failed: {error}")
    if isinstance(error, json.JSONDecodeError):
        # db.json is damaged, it is only a cache so start over
        with _lock:
            _open().drop_tables()


def load(url: str, params: dict | None = None) -> niquests.Response | None:
    """Return a cached response, or None on a miss. The cache never raises."""
    if TTL <= 0:
        return None
    try:
        with _lock:
            row = _open().get(Query().key == _key(url, params))
        if row is None or row["expires"] <= time.time():
            return None

        response = niquests.Response()
        response.status_code = 200
        response.url = row["url"]
        response.encoding = row["encoding"]
        response._content = zlib.decompress(base64.b64decode(row["body"]))
        return response
    except Exception as e:
        _failed("load", e)
        return None


def save(url: str, params: dict | None, response: niquests.Response) -> None:
    """Store a successful (200) response. The cache never raises."""
    if TTL <= 0 or response.status_code != 200:
        return
    try:
        now = time.time()
        with _lock:
            db = _open()
            db.remove(Query().expires <= now)
            db.upsert(
                {
                    "key": _key(url, params),
                    "url": response.url,
                    "encoding": response.encoding,
                    "body": base64.b64encode(zlib.compress(response.content)).decode(),
                    "expires": now + TTL,
                },
                Query().key == _key(url, params),
            )
    except Exception as e:
        _failed("save", e)
