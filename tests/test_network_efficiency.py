import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
os.environ["ISHANI_NO_DASHBOARD"] = "1"  # force: tests must never write live Mongo

import mongo_store
import mongo_logger
import bot


def check(name, ok, extra=""):
    if not ok:
        raise AssertionError(f"{name}: {extra}")
    print("PASS ", name)


class FakeCollection:
    def __init__(self, stored=None):
        self.upserts = []
        self.inserts = []
        self.stored = stored or {}

    def find_one(self, filt, projection=None):
        doc = self.stored.get(filt["_id"])
        return doc

    def update_one(self, filt, update, upsert=False):
        self.upserts.append((filt["_id"], update["$set"]["payload"]))
        self.stored[filt["_id"]] = {"payload": update["$set"]["payload"]}

    def insert_many(self, docs, ordered=False):
        self.inserts.extend(docs)

    def insert_one(self, doc):
        self.inserts.append(doc)
        return type("R", (), {"inserted_id": "x"})()


def test_state_saves_coalesce():
    fake = FakeCollection()
    original_get = mongo_store._get_collection
    original_enabled = mongo_store.enabled
    mongo_store._get_collection = lambda: fake
    mongo_store.enabled = lambda: True
    try:
        mongo_store._pending.clear()
        # 100 saves of the same key in a burst: ZERO network writes on the
        # hot path (before: 100 upserts of the whole payload).
        for i in range(100):
            mongo_store.save_state("data_json", {"users": {str(i): i}})
        check("no network on burst saves", len(fake.upserts) == 0, len(fake.upserts))
        check("only latest payload pending", mongo_store._pending["data_json"] == {"users": {"99": 99}})
        written = mongo_store.flush_state()
        check("flush writes once", written == 1 and len(fake.upserts) == 1, (written, len(fake.upserts)))
        check("flush sent latest", fake.upserts[0][1] == {"users": {"99": 99}})
        check("pending cleared after flush", mongo_store.pending_count() == 0)
    finally:
        mongo_store._get_collection = original_get
        mongo_store.enabled = original_enabled
        mongo_store._pending.clear()


def test_saver_thread_flushes():
    fake = FakeCollection()
    original_get = mongo_store._get_collection
    original_enabled = mongo_store.enabled
    mongo_store._get_collection = lambda: fake
    mongo_store.enabled = lambda: True
    mongo_store._saver_started = False
    mongo_store._saver_stop.clear()
    try:
        mongo_store._FLUSH_INTERVAL_S = 0.2
        check("saver starts", mongo_store.start_saver() is True)
        check("saver idempotent", mongo_store.start_saver() is False)
        mongo_store.save_state("persona_json", {"v": 1})
        mongo_store.save_state("persona_json", {"v": 2})
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not fake.upserts:
            time.sleep(0.05)
        check("saver flushed in background", len(fake.upserts) >= 1, fake.upserts)
        check("saver sent latest only", fake.upserts[-1][1] == {"v": 2}, fake.upserts)
    finally:
        mongo_store._saver_stop.set()
        time.sleep(0.3)
        mongo_store._saver_started = False
        mongo_store._get_collection = original_get
        mongo_store.enabled = original_enabled
        mongo_store._pending.clear()


def test_chat_log_batches():
    fake = FakeCollection()
    original_get = mongo_logger._get_collection
    mongo_logger._get_collection = lambda: fake
    try:
        mongo_logger._insert_batch([{"a": 1}, {"a": 2}, {"a": 3}])
        check("batch insert_many used", len(fake.inserts) == 3, len(fake.inserts))
        mongo_logger._insert_batch([])
        check("empty batch no-op", len(fake.inserts) == 3)
    finally:
        mongo_logger._get_collection = original_get


def test_shrink_guard_blocks_empty_over_real():
    stored_users = {str(1000 + i): {"user_id": 1000 + i, "started_bot": True} for i in range(105)}
    fake = FakeCollection(stored={"data_json": {"payload": {"users": stored_users, "groups": {}}}})
    original_get = mongo_store._get_collection
    mongo_store._get_collection = lambda: fake
    try:
        ok = mongo_store._upsert_now("data_json", {"users": {"2": {"user_id": 2}}})
        check("shrink refused", ok is False and len(fake.upserts) == 0)
        check("stored untouched", len(fake.stored["data_json"]["payload"]["users"]) == 105)
        ok2 = mongo_store._upsert_now("data_json", {"users": stored_users})
        check("full-size write allowed", ok2 is True and len(fake.upserts) == 1)
    finally:
        mongo_store._get_collection = original_get


def test_saver_respects_key_min_interval():
    # data_json writes are capped at one per _KEY_MIN_INTERVAL_S window even
    # if the saver ticks faster — this is what stops the ~750KB document
    # being re-uploaded every second under chat load.
    fake = FakeCollection()
    original_get = mongo_store._get_collection
    original_enabled = mongo_store.enabled
    mongo_store._get_collection = lambda: fake
    mongo_store.enabled = lambda: True
    mongo_store._saver_started = False
    mongo_store._saver_stop.clear()
    mongo_store._pending.clear()
    mongo_store._last_written.clear()
    try:
        mongo_store._FLUSH_INTERVAL_S = 0.2
        check("saver starts (interval test)", mongo_store.start_saver() is True)
        mongo_store.save_state("data_json", {"users": {"1": {}}})
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not fake.upserts:
            time.sleep(0.05)
        check("first data_json write lands", len(fake.upserts) == 1, len(fake.upserts))
        # Immediate second save must be held back by the 10s key window.
        mongo_store.save_state("data_json", {"users": {"2": {}}})
        time.sleep(0.9)
        check("second write held by min-interval", len(fake.upserts) == 1, len(fake.upserts))
        check("held payload still pending", mongo_store.pending_count() == 1)
        # flush_state forces it now (critical saves / shutdown).
        written = mongo_store.flush_state()
        check("flush overrides min-interval", written == 1 and len(fake.upserts) == 2)
    finally:
        mongo_store._saver_stop.set()
        time.sleep(0.3)
        mongo_store._saver_started = False
        mongo_store._FLUSH_INTERVAL_S = 5.0
        mongo_store._get_collection = original_get
        mongo_store.enabled = original_enabled
        mongo_store._pending.clear()
        mongo_store._last_written.clear()


def test_chat_cache_hits():
    import tempfile, json as _json
    from pathlib import Path as _P
    with tempfile.TemporaryDirectory() as td:
        path = _P(td) / "data.json"
        path.write_text(_json.dumps({"users": {}}), encoding="utf-8")
        dm = bot.DataManager(str(path))
        dm.CHAT_DIR = _P(td) / "chats"
        dm.append_chat(777, "CacheUser", "user", "hello cache", scope="private")
        loads = {"n": 0}
        original = bot.mongo_store.load_state
        bot.mongo_store.load_state = lambda k: (loads.__setitem__("n", loads["n"] + 1) or original(k))
        try:
            r1 = dm.load_chat(777, "CacheUser")
            r2 = dm.load_chat(777, "CacheUser")
        finally:
            bot.mongo_store.load_state = original
        check("chat served from cache (no Mongo reload)", loads["n"] == 0, loads)
        check("cached record intact", r1["user_id"] == 777 and r2["user_id"] == 777)


def test_persona_cached():
    bot._PERSONA_CACHE["data"] = {"master_prompt": "cached prompt", "x": 1}
    bot._PERSONA_CACHE["at"] = bot._time.monotonic()
    check("persona served from cache", bot.load_persona().get("master_prompt") == "cached prompt")
    bot._PERSONA_CACHE["data"] = None
    bot._PERSONA_CACHE["at"] = 0.0


def main():
    test_state_saves_coalesce()
    test_saver_thread_flushes()
    test_chat_log_batches()
    test_shrink_guard_blocks_empty_over_real()
    test_saver_respects_key_min_interval()
    test_chat_cache_hits()
    test_persona_cached()
    print("ALL NETWORK EFFICIENCY CHECKS PASSED")


if __name__ == "__main__":
    main()
