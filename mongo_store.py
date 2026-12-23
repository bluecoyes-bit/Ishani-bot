"""Mongo-primary state store for every runtime JSON document.

JSON files are still written as a crash-safe local mirror, but MongoDB is the
source of truth when it is configured. Nothing is deleted here: the first run
seeds Mongo from whatever JSON files already exist, and later reads prefer the
Mongo copy.

The store is intentionally fail-open. A Mongo outage prints a warning and the
bot keeps using/local-writing the last known JSON mirror instead of crashing.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time as _time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_URI_ENV = "MONGODB_URI"
_DB_ENV = "MONGODB_DB"
_STATE_COLLECTION_ENV = "MONGODB_STATE_COLLECTION"
_NO_DASHBOARD_ENV = "ISHANI_NO_DASHBOARD"
_OPT_OUT_ENV = "ISHANI_MONGO_STORAGE"

DEFAULT_DB = "ai_model_chat_db"
DEFAULT_STATE_COLLECTION = "app_state"

DATA_JSON_KEY = "data_json"
PERSONA_JSON_KEY = "persona_json"
CHAT_KEY_PREFIX = "chat:"

_lock = threading.RLock()
_client = None
_collection = None

# --- Write coalescing (network saver) -------------------------------------
# save_state() used to push the ENTIRE payload to Mongo on EVERY call, and
# chat code calls it dozens of times a minute (every message saves state):
# same document uploaded over and over. Now save_state() only records the
# latest payload per key in memory; ONE background thread upserts dirty
# keys, at most once per _FLUSH_INTERVAL_S. Rapid bursts collapse into a
# single network write. flush_state() forces an immediate write (tests,
# shutdown, dashboard-critical saves).
_FLUSH_INTERVAL_S = 5.0
# Per-key minimum seconds between network writes. data_json is a ~750KB
# document: at 1s flush under chat load it alone burned ~25-30MB/hour of
# egress (the steady baseline on the Render graph). 10s caps it at ~5-6x less
# while changes still land well within any user-visible delay.
_KEY_MIN_INTERVAL_S: Dict[str, float] = {DATA_JSON_KEY: 10.0}
_MAX_PAYLOAD_CHARS = 8_000_000  # skip absurd payloads instead of uploading them
_pending: Dict[str, Any] = {}
_last_written: Dict[str, float] = {}
_saver_started = False
_saver_stop = threading.Event()
_last_guard_log = 0.0


def enabled() -> bool:
    """True when Mongo should be the source of truth for runtime state."""
    if os.environ.get(_NO_DASHBOARD_ENV, "").strip() == "1":
        return False
    opt_out = os.environ.get(_OPT_OUT_ENV, "1").strip().lower()
    if opt_out in {"0", "false", "no", "off"}:
        return False
    uri = os.environ.get(_URI_ENV, "").strip()
    return bool(uri) and "<db_password>" not in uri


def database_name() -> str:
    return os.environ.get(_DB_ENV, "").strip() or DEFAULT_DB


def state_collection_name() -> str:
    return os.environ.get(_STATE_COLLECTION_ENV, "").strip() or DEFAULT_STATE_COLLECTION


def chat_state_key(user_id: int) -> str:
    return f"{CHAT_KEY_PREFIX}{int(user_id)}"


def _get_collection():
    global _client, _collection
    if not enabled():
        return None
    with _lock:
        if _collection is not None:
            return _collection
        try:
            from pymongo import MongoClient
        except Exception as exc:
            # Fail-open as documented: a missing driver must never crash the bot
            # (the .venv shipped without pymongo even though requirements lists it).
            print(f"⚠️ pymongo unavailable, Mongo state disabled: {exc}", flush=True)
            return None

        uri = os.environ[_URI_ENV].strip()
        _client = MongoClient(
            uri,
            # 3s was too tight for Atlas SRV cold connects: a single slow
            # handshake made startup fall back to the stale local mirror.
            serverSelectionTimeoutMS=10000,
            connectTimeoutMS=10000,
            socketTimeoutMS=15000,
            # Bandwidth: compress wire traffic (zlib), keep write ack on so
            # failures surface instead of silently discarding state.
            compressors="zlib",
            w=1,
            maxPoolSize=10,
        )
        _collection = _client[database_name()][state_collection_name()]
        return _collection


def _upsert_now(key: str, payload: Any) -> bool:
    """One immediate upsert. Returns False on error; never throws.

    Shrink-guard: never replace a stored document with a drastically
    smaller payload (data_json with far fewer users than stored). This
    blocks the stale-mirror race where a fresh-boot instance (bad Mongo
    auth / filesystem reset) overwrites the real state with an empty one.
    """
    collection = _get_collection()
    if collection is None:
        return False
    try:
        if key == DATA_JSON_KEY and isinstance(payload, dict):
            existing = collection.find_one({"_id": key}, {"payload.users": 1, "payload.groups": 1})
            if isinstance(existing, dict):
                ep = existing.get("payload") or {}
                stored_users = ep.get("users") if isinstance(ep.get("users"), dict) else {}
                new_users = payload.get("users") if isinstance(payload.get("users"), dict) else {}
                if len(stored_users) > 20 and len(new_users) < len(stored_users) * 0.5:
                    global _last_guard_log
                    now = _time.monotonic()
                    if now - _last_guard_log > 60:
                        _last_guard_log = now
                        print(
                            f"🛑 Mongo shrink-guard [{key}]: refusing {len(new_users)} users "
                            f"over stored {len(stored_users)} (stale/fresh instance?)",
                            flush=True,
                        )
                    return False
        collection.update_one(
            {"_id": key},
            {
                "$set": {
                    "payload": copy.deepcopy(payload),
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            upsert=True,
        )
        return True
    except Exception as exc:
        print(f"⚠️ Mongo state save failed [{key}]: {exc}", flush=True)
        return False


def _saver_loop() -> None:
    """Background flusher: at most one upsert per dirty key per interval,
    honouring per-key minimum intervals (data_json: max 1 write/10s)."""
    while not _saver_stop.is_set():
        _time.sleep(_FLUSH_INTERVAL_S)
        now = _time.monotonic()
        with _lock:
            due = {k: v for k, v in _pending.items()
                   if now - _last_written.get(k, 0.0) >= _KEY_MIN_INTERVAL_S.get(k, _FLUSH_INTERVAL_S)}
            for k in due:
                _pending.pop(k, None)
        for key, payload in due.items():
            if _upsert_now(key, payload):
                with _lock:
                    _last_written[key] = _time.monotonic()
            else:
                # Re-queue so the next tick retries (fail-open, no loss).
                with _lock:
                    _pending.setdefault(key, payload)


def start_saver() -> bool:
    """Start the single coalescing writer. Idempotent."""
    global _saver_started
    if _saver_started or not enabled():
        return False
    with _lock:
        if _saver_started:
            return False
        _saver_started = True
    threading.Thread(target=_saver_loop, name="ishani-mongo-saver", daemon=True).start()
    return True


def flush_state() -> int:
    """Force-write all pending keys now. Returns number of documents written."""
    with _lock:
        batch = dict(_pending)
        _pending.clear()
    written = 0
    for key, payload in batch.items():
        if _upsert_now(key, payload):
            written += 1
        else:
            with _lock:
                _pending.setdefault(key, payload)
    return written


def pending_count() -> int:
    with _lock:
        return len(_pending)


def load_state(key: str) -> Optional[Any]:
    """Read one state document. Missing/disabled/failed reads return None."""
    collection = _get_collection()
    if collection is None:
        return None
    try:
        document = collection.find_one({"_id": key})
        if not isinstance(document, dict) or "payload" not in document:
            return None
        return document["payload"]
    except Exception as exc:
        print(f"⚠️ Mongo state load failed [{key}]: {exc}", flush=True)
        return None


def save_state(key: str, payload: Any) -> bool:
    """Queue one state document for the coalescing saver. Never throws.

    Zero network on the hot path: the latest payload per key is kept in
    memory and upserted by the single saver thread (see _saver_loop).
    Returns True when queued (or when Mongo is disabled — callers treat
    state as locally mirrored, same fail-open contract as before).
    """
    if not enabled():
        return False
    try:
        text_len = len(json.dumps(payload, ensure_ascii=False, default=str))
    except Exception:
        return False
    if text_len > _MAX_PAYLOAD_CHARS:
        print(f"⚠️ Mongo state save skipped [{key}]: payload {text_len} chars > cap", flush=True)
        return False
    with _lock:
        _pending[key] = copy.deepcopy(payload)
    start_saver()
    return True


def state_keys() -> List[str]:
    collection = _get_collection()
    if collection is None:
        return []
    try:
        return sorted(str(key) for key in collection.distinct("_id"))
    except Exception as exc:
        print(f"⚠️ Mongo state key scan failed: {exc}", flush=True)
        return []


def seed_json_file(path: Path, key: str, force: bool = False) -> bool:
    """Seed one Mongo document from a JSON file without overwriting existing data."""
    if not path.exists():
        return False
    if not force and load_state(key) is not None:
        return False
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"⚠️ Mongo seed skipped {path.name}: {exc}", flush=True)
        return False
    if not isinstance(payload, dict):
        return False
    return save_state(key, payload)


def seed_all(root: Path = Path(".")) -> List[str]:
    """Seed data.json, persona.json and every chats/<id>.json into Mongo."""
    if not enabled():
        return []
    seeded: List[str] = []
    for path, key in (
        (root / "data.json", DATA_JSON_KEY),
        (root / "persona.json", PERSONA_JSON_KEY),
    ):
        if seed_json_file(path, key):
            seeded.append(key)
    chat_dir = root / "chats"
    if chat_dir.exists():
        for path in sorted(chat_dir.glob("*.json")):
            key = chat_state_key(int(path.stem)) if path.stem.isdigit() else f"chat:{path.stem}"
            if seed_json_file(path, key):
                seeded.append(key)
    if seeded:
        print(f"☁️ Mongo state seeded: {len(seeded)} document(s)", flush=True)
    return seeded
