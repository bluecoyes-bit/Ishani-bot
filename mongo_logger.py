"""Optional, fail-open MongoDB logger for AI chat analysis.

Every document captures one user turn, the exact reply that was sent, the chat
history that preceded it, and the model/persona context used. Logging never
blocks a reply: documents go through a small daemon queue and a missing Mongo
configuration or a failed write is only printed, never raised into chat code.

Set ISHANI_MONGO_LOGGING=0 (or ISHANI_NO_DASHBOARD=1 in test harnesses) to turn
this off without changing code.
"""

from __future__ import annotations

import os
import queue
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

_URI_ENV = "MONGODB_URI"
_DB_ENV = "MONGODB_DB"
_COLL_ENV = "MONGODB_COLLECTION"

DEFAULT_DB = "ai_model_chat_db"
DEFAULT_COLLECTION = "ai_model_chat_history"

_MAX_TEXT = 4000
_MAX_HISTORY = 40
_MAX_QUEUE = 1000

_client = None
_collection = None
_lock = threading.Lock()
_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=_MAX_QUEUE)
_worker_started = False


def enabled() -> bool:
    """True only when a real URI is configured and logging is not opted out."""
    if os.environ.get("ISHANI_NO_DASHBOARD", "").strip() == "1":
        return False
    opt_out = os.environ.get("ISHANI_MONGO_LOGGING", "1").strip().lower()
    if opt_out in {"0", "false", "no", "off"}:
        return False
    uri = os.environ.get(_URI_ENV, "").strip()
    return bool(uri) and "<db_password>" not in uri


def _clip(value: Any, limit: int = _MAX_TEXT) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[:limit] + "…[truncated]"


def _clean_history(history: Optional[List[Dict[str, Any]]]) -> List[Dict[str, str]]:
    cleaned: List[Dict[str, str]] = []
    for item in (history or [])[-_MAX_HISTORY:]:
        if not isinstance(item, dict):
            continue
        cleaned.append({
            "at": _clip(item.get("at"), 40),
            "role": _clip(item.get("role"), 30),
            "text": _clip(item.get("text"), _MAX_TEXT),
        })
    return cleaned


def build_document(
    *,
    user_id: int,
    first_name: str,
    user_text: str,
    model_reply: str,
    history: Optional[List[Dict[str, Any]]] = None,
    raw_model_reply: Optional[str] = None,
    system_instruction: Optional[str] = None,
    provider: Optional[str] = None,
    endpoint: Optional[str] = None,
    model: Optional[str] = None,
    scope: str = "private",
    source: str = "telegram",
    response_kind: str = "ai",
    status: str = "ok",
    keyword_match: Optional[str] = None,
    persona_version: Optional[int] = None,
    latency_ms: Optional[int] = None,
    error: Optional[str] = None,
) -> Dict[str, Any]:
    """Build one bounded analysis document. No secrets or raw API keys included."""
    return {
        "created_at": datetime.now(timezone.utc),
        "source": _clip(source, 40),
        "scope": _clip(scope, 80),
        "user_id": int(user_id or 0),
        "first_name": _clip(first_name, 120),
        "user_text": _clip(user_text),
        "model_reply": _clip(model_reply),
        "raw_model_reply": _clip(raw_model_reply if raw_model_reply is not None else model_reply),
        "chat_history": _clean_history(history),
        "chat_history_size": len(history or []),
        "system_instruction": _clip(system_instruction, _MAX_TEXT) if system_instruction else "",
        "provider": _clip(provider, 60),
        "endpoint": _clip(endpoint, 300),
        "model": _clip(model, 120),
        "response_kind": _clip(response_kind, 60),
        "status": _clip(status, 60),
        "keyword_match": _clip(keyword_match, 120) if keyword_match else "",
        "persona_version": persona_version,
        "latency_ms": int(latency_ms or 0),
        "error": _clip(error, 500) if error else "",
    }


def _get_collection():
    global _client, _collection
    if not enabled():
        return None
    with _lock:
        if _client is None:
            try:
                from pymongo import MongoClient
            except Exception as exc:
                print(f"⚠️ pymongo unavailable, Mongo logging disabled: {exc}", flush=True)
                return None
            _client = MongoClient(
                os.environ[_URI_ENV].strip(),
                serverSelectionTimeoutMS=10000,
                connectTimeoutMS=10000,
                socketTimeoutMS=15000,
                compressors="zlib",
                w=1,
                maxPoolSize=10,
            )
        if _collection is None:
            db = _client[os.environ.get(_DB_ENV, DEFAULT_DB).strip() or DEFAULT_DB]
            name = os.environ.get(_COLL_ENV, DEFAULT_COLLECTION).strip() or DEFAULT_COLLECTION
            _collection = db[name]
        return _collection


def insert_now(document: Dict[str, Any]) -> Optional[str]:
    """Synchronous insert. Used by the worker and by setup verification."""
    collection = _get_collection()
    if collection is None:
        return None
    result = collection.insert_one(document)
    return str(result.inserted_id)


def _insert_batch(documents: List[Dict[str, Any]]) -> None:
    """One round-trip for a whole batch (was: one insert per chat turn)."""
    if not documents:
        return
    collection = _get_collection()
    if collection is None:
        return
    try:
        collection.insert_many(documents, ordered=False)
    except Exception as exc:
        print(f"⚠️ Mongo chat log batch failed ({len(documents)} docs): {exc}", flush=True)


def _worker() -> None:
    """Drain the queue in batches: collect up to 50 docs (or 0.5s), insert once."""
    import time as _t
    while True:
        first = _queue.get()
        batch = [first]
        deadline = _t.monotonic() + 0.5
        while len(batch) < 50:
            remaining = deadline - _t.monotonic()
            if remaining <= 0:
                break
            try:
                batch.append(_queue.get(timeout=remaining))
            except Exception:
                break
        try:
            _insert_batch(batch)
        finally:
            for _ in batch:
                try:
                    _queue.task_done()
                except Exception:
                    pass


def start_worker() -> bool:
    """Start one daemon writer; safe to call on every log attempt."""
    global _worker_started
    if not enabled() or _worker_started:
        return False
    with _lock:
        if _worker_started:
            return False
        threading.Thread(target=_worker, name="ishani-mongo-logger", daemon=True).start()
        _worker_started = True
    return True


def log_chat(document: Dict[str, Any]) -> bool:
    """Queue one document without ever blocking the chat reply."""
    if not enabled():
        return False
    start_worker()
    try:
        _queue.put_nowait(document)
        return True
    except queue.Full:
        print("⚠️ Mongo chat log queue full; dropped one document", flush=True)
        return False


def ping() -> bool:
    """Verify credentials/network without inserting or deleting anything."""
    collection = _get_collection()
    if collection is None:
        return False
    collection.database.client.admin.command("ping")
    return True


def _empty_overview() -> Dict[str, Any]:
    empty_card = {"documents": 0, "unique_users": 0, "models": []}
    return {
        "cards": {"users": dict(empty_card), "ai_model": dict(empty_card), "admins": dict(empty_card)},
        "recent": {"users": [], "ai_model": [], "admins": []},
        "total_documents": 0,
    }


def _public_turn(document: Dict[str, Any]) -> Dict[str, Any]:
    created = document.get("created_at")
    if hasattr(created, "isoformat"):
        created_text = created.isoformat()
    else:
        created_text = str(created or "")
    return {
        "id": str(document.get("_id") or ""),
        "user_id": int(document.get("user_id") or 0),
        "first_name": str(document.get("first_name") or ""),
        "user_text": str(document.get("user_text") or ""),
        "model_reply": str(document.get("model_reply") or ""),
        "response_kind": str(document.get("response_kind") or ""),
        "status": str(document.get("status") or ""),
        "model": str(document.get("model") or ""),
        "scope": str(document.get("scope") or ""),
        "created_at": created_text,
    }


def chat_overview(admin_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """Aggregate chat-log documents into user / AI model / admin cards."""
    result = _empty_overview()
    collection = _get_collection()
    if collection is None:
        return result

    admins = [int(value) for value in (admin_ids or []) if isinstance(value, int) or str(value).isdigit()]
    # Aggregation expressions (for $cond) and find filters (for recent lists)
    # use different syntax, so keep both forms.
    admin_condition = {"$in": ["$user_id", admins]} if admins else {"$eq": ["$user_id", -1]}
    ai_condition = {"$in": ["$response_kind", ["ai", "ai_retry"]]}
    admin_query = {"user_id": {"$in": admins}} if admins else {"user_id": -1}
    ai_query = {"response_kind": {"$in": ["ai", "ai_retry"]}}
    user_query = {"user_id": {"$nin": admins}} if admins else {"user_id": {"$ne": -1}}

    projection = {
        "_id": 1, "user_id": 1, "first_name": 1, "user_text": 1,
        "model_reply": 1, "response_kind": 1, "status": 1,
        "model": 1, "scope": 1, "created_at": 1,
    }

    def _recent(match: Dict[str, Any]) -> List[Dict[str, Any]]:
        docs = list(collection.find(match, projection).sort("created_at", -1).limit(5))
        return [_public_turn(doc) for doc in docs]

    try:
        pipeline = [{
            "$group": {
                "_id": None,
                "total": {"$sum": 1},
                "user_docs": {"$sum": {"$cond": [admin_condition, 0, 1]}},
                "admin_docs": {"$sum": {"$cond": [admin_condition, 1, 0]}},
                "ai_docs": {"$sum": {"$cond": [ai_condition, 1, 0]}},
                "user_ids": {"$addToSet": {"$cond": [admin_condition, None, "$user_id"]}},
                "admin_ids": {"$addToSet": {"$cond": [admin_condition, "$user_id", None]}},
                "ai_ids": {"$addToSet": {"$cond": [ai_condition, "$user_id", None]}},
                "user_models": {"$addToSet": {"$cond": [admin_condition, None, "$model"]}},
                "admin_models": {"$addToSet": {"$cond": [admin_condition, "$model", None]}},
                "ai_models": {"$addToSet": {"$cond": [ai_condition, "$model", None]}},
            }
        }]
        rows = list(collection.aggregate(pipeline))
        row = rows[0] if rows else {}

        def _card(docs_key: str, ids_key: str, models_key: str) -> Dict[str, Any]:
            ids = {value for value in (row.get(ids_key) or []) if value is not None}
            models = sorted({str(value) for value in (row.get(models_key) or []) if value})
            return {
                "documents": int(row.get(docs_key) or 0),
                "unique_users": len(ids),
                "models": models[:20],
            }

        result["cards"] = {
            "users": _card("user_docs", "user_ids", "user_models"),
            "ai_model": _card("ai_docs", "ai_ids", "ai_models"),
            "admins": _card("admin_docs", "admin_ids", "admin_models"),
        }
        result["total_documents"] = int(row.get("total") or 0)
        result["recent"] = {
            "users": _recent(user_query),
            "ai_model": _recent(ai_query),
            "admins": _recent(admin_query),
        }
    except Exception as exc:
        print(f"⚠️ Mongo chat overview failed: {exc}", flush=True)
    return result


def user_turn_counts(admin_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """Number of logged non-admin turns per user, for the dashboard user list."""
    counts: Dict[int, int] = {}
    collection = _get_collection()
    if collection is None:
        return counts
    admins = [int(value) for value in (admin_ids or []) if isinstance(value, (int, str)) and str(value).isdigit()]
    match = {"user_id": {"$nin": admins}} if admins else {}
    try:
        rows = collection.aggregate([
            {"$match": match},
            {"$group": {"_id": "$user_id", "count": {"$sum": 1}}},
        ])
        for row in rows:
            user_id = row.get("_id")
            if user_id is not None:
                counts[int(user_id)] = int(row.get("count") or 0)
    except Exception as exc:
        print(f"⚠️ Mongo user turn counts failed: {exc}", flush=True)
    return counts
