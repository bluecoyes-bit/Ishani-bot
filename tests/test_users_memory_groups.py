import asyncio
import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
os.environ["ISHANI_NO_DASHBOARD"] = "1"  # force local JSON only; never touch live Mongo

import bot


def check(name, ok, extra=""):
    if not ok:
        raise AssertionError(f"{name}: {extra}")
    print("PASS ", name)


def make_dm(tmp: Path, data=None):
    path = tmp / "data.json"
    path.write_text(json.dumps(data or {"users": {}, "groups": {}}), encoding="utf-8")
    dm = bot.DataManager(str(path))
    dm.CHAT_DIR = tmp / "chats"  # never write into the real chats/ dir
    return dm


def test_start_creates_user_and_memory():
    with tempfile.TemporaryDirectory() as td:
        dm = make_dm(Path(td))
        dm.mark_started(3333, first_name="Starty", username="starty")
        check("started user in users", "3333" in dm.data["users"])
        check("started user flagged", dm.data["users"]["3333"].get("started_bot") is True)
        check("started user has memory file", (Path(td) / "chats" / "3333.json").exists())


def test_group_chat_creates_user_entry():
    with tempfile.TemporaryDirectory() as td:
        dm = make_dm(Path(td))
        dm.append_chat(4444, "GroupOnly", "user", "hello group", scope="group:-1001")
        check("memory-first user in users", "4444" in dm.data["users"])
        check("memory-first user named", dm.data["users"]["4444"]["first_name"] == "GroupOnly")
        # Group chat is NOT /start: flag stays unset, evidence flags show where.
        check("group chatter not marked started", not dm.data["users"]["4444"].get("started_bot"))
        check("group evidence stamped", dm.data["users"]["4444"].get("has_group_chat") is True)
        check("no private evidence", not dm.data["users"]["4444"].get("has_private_chat"))
        dm.append_chat(4444, "GroupOnly", "user", "hi dm", scope="private")
        check("dm evidence stamped on private chat", dm.data["users"]["4444"].get("has_private_chat") is True)
        check("directory exposes evidence", dm.user_directory()[0]["has_group_chat"] is True)


def test_observe_group_preserves_owner():
    with tempfile.TemporaryDirectory() as td:
        dm = make_dm(Path(td), {"users": {}, "groups": {
            "-1005": {"group_id": -1005, "owner_id": 77, "business": {"name": "My Group"}, "settings": {}}}})
        record = dm.observe_group(-1005, "Telegram Title")
        check("owner preserved", record["owner_id"] == 77)
        check("operator name wins over title", record["business"]["name"] == "My Group")
        fresh = dm.observe_group(-1006, "New Group")
        check("unassigned group observed", fresh["group_id"] == -1006 and fresh["business"]["name"] == "New Group")
        check("observed group is master-visible", -1006 in dm.visible_group_ids(bot.ADMIN_ID))


def test_sync_reconciles_users_memory_groups():
    store = {
        "chat:1111": {
            "user_id": 1111, "name": "Memory Only",
            "memory": {"about": "", "topics": [], "last_focus": "", "facts": []},
            "conversations": {
                "private": {"sections": {"2026-01-01": [
                    {"at": "2026-01-01T01:00:00", "role": "user", "text": "hi"}]}},
                "group:-100123": {"sections": {"2026-01-01": [
                    {"at": "2026-01-01T01:00:00", "role": "user", "text": "group hi"}]}},
            },
        },
    }
    saved = {}

    def fake_load(key):
        return copy.deepcopy(store.get(key))

    def fake_save(key, payload):
        saved[key] = copy.deepcopy(payload)
        store[key] = copy.deepcopy(payload)  # later reads in the same sync see it
        return True

    originals = (bot.mongo_store.enabled, bot.mongo_store.state_keys,
                 bot.mongo_store.load_state, bot.mongo_store.save_state)
    bot.mongo_store.enabled = lambda: True
    bot.mongo_store.state_keys = lambda: sorted(store.keys()) + list(saved.keys())
    bot.mongo_store.load_state = fake_load
    bot.mongo_store.save_state = fake_save
    try:
        with tempfile.TemporaryDirectory() as td:
            dm = make_dm(Path(td), {"users": {
                "2222": {"user_id": 2222, "first_name": "Starter", "started_bot": True,
                         "message_count": 1},
                "5555": {"user_id": 5555, "first_name": "Ghost", "message_count": 3}},
                "groups": {
                    "-100999": {"group_id": -100999, "business": {}, "settings": {}, "source": "observed",
                                "stats": {"bot_error": "Chat not found"}},
                    "-100888": {"group_id": -100888, "business": {"name": "Real Silent Group"}, "settings": {}}}})
            report = dm.sync_users_and_memory()
            check("memory-only user created in users", report["users_created"] == 1, report)
            check("memory-only user listed", any(u["user_id"] == 1111 for u in dm.user_directory()))
            check("started user memory created", report["memory_created"] == 1, report)
            check("started user memory saved to mongo", "chat:2222" in saved)
            check("group from memory scope observed", report["groups_observed"] == 1, report)
            check("observed group known", dm.get_group(-100123) is not None)
            created = dm.data["users"]["1111"]
            check("sync stamps private evidence", created.get("has_private_chat") is True)
            check("sync stamps group evidence", created.get("has_group_chat") is True)
            check("sync-created user never falsely started", not created.get("started_bot"))
            check("ghost user pruned", report.get("ghosts_pruned") == 1 and "5555" not in dm.data["users"], report)
            check("ghost group pruned", report.get("groups_pruned") == 1 and dm.get_group(-100999) is None, report)
            check("titled silent group kept", dm.get_group(-100888) is not None)
    finally:
        (bot.mongo_store.enabled, bot.mongo_store.state_keys,
         bot.mongo_store.load_state, bot.mongo_store.save_state) = originals


class FakeTelegramBot:
    id = 999

    def __init__(self, status):
        self._status = status

    async def get_chat(self, chat_id):
        return SimpleNamespace(title="Live Group")

    async def get_chat_member_count(self, chat_id):
        return 42

    async def get_chat_administrators(self, chat_id):
        return [SimpleNamespace(), SimpleNamespace()]

    async def get_chat_member(self, chat_id, user_id):
        check("bot asks about itself", user_id == 999)
        return SimpleNamespace(status=self._status, can_delete_messages=True,
                               can_pin_messages=False, can_invite_users=True)


def test_refresh_sets_bot_is_admin():
    original_app, original_data = bot.BOT_APP, bot.dm.data
    stub_save = bot.dm.save
    bot.dm.data = {"users": {}, "groups": {"-1007": {"group_id": -1007, "business": {}, "settings": {}}}}
    bot.dm.save = lambda: None
    try:
        bot.BOT_APP = SimpleNamespace(bot=FakeTelegramBot(SimpleNamespace(value="administrator")))
        asyncio.run(bot._refresh_group_stats_async([-1007]))
        stats = bot.dm.get_group(-1007)["stats"]
        check("bot_is_admin true", stats["bot_is_admin"] is True, stats)
        check("bot permissions captured", stats["bot_permissions"]["can_delete_messages"] is True)
        check("title filled business name", bot.dm.get_group(-1007)["business"]["name"] == "Live Group")

        bot.BOT_APP = SimpleNamespace(bot=FakeTelegramBot(SimpleNamespace(value="member")))
        asyncio.run(bot._refresh_group_stats_async([-1007]))
        stats = bot.dm.get_group(-1007)["stats"]
        check("bot_is_admin false for plain member", stats["bot_is_admin"] is False, stats)
    finally:
        bot.BOT_APP, bot.dm.data, bot.dm.save = original_app, original_data, stub_save


def test_broadcast_stats_aggregation():
    with tempfile.TemporaryDirectory() as td:
        dm = make_dm(Path(td))
        original = bot.dm
        bot.dm = dm
        try:
            dm.record_broadcast(1, "web:users", [
                {"user_id": 10, "ok": True}, {"user_id": 11, "ok": True},
                {"user_id": 12, "ok": False, "error": "blocked"},
            ])
            dm.record_broadcast(1, "web:groups", [
                {"group_id": -1, "ok": True}, {"group_id": -2, "ok": False, "error": "chat not found"},
            ])
            log = dm.data.get("broadcast_log") or []
            check("two broadcasts logged", len(log) == 2, log)
            sent = sum(int(e.get("sent") or 0) for e in log)
            failed = sum(int(e.get("failed") or 0) for e in log)
            check("totals counted", (sent, failed) == (3, 2), (sent, failed))
            user_entries = [e for e in log if str(e.get("scope") or "").startswith("web:users")]
            check("user broadcast in recent", len(user_entries) == 1 and user_entries[0]["sent"] == 2)
            fails = [r for r in user_entries[0]["results"] if not r.get("ok")]
            check("failure detail kept", len(fails) == 1 and fails[0]["user_id"] == 12)
        finally:
            bot.dm = original


def main():
    test_broadcast_stats_aggregation()
    test_start_creates_user_and_memory()
    test_group_chat_creates_user_entry()
    test_observe_group_preserves_owner()
    test_sync_reconciles_users_memory_groups()
    test_refresh_sets_bot_is_admin()
    print("ALL USERS/MEMORY/GROUPS CHECKS PASSED")


if __name__ == "__main__":
    main()
