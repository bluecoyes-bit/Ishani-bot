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
os.environ["ISHANI_NO_DASHBOARD"] = "1"  # force: tests must never write live Mongo

import bot


def check(name, ok, extra=""):
    if not ok:
        raise AssertionError(f"{name}: {extra}")
    print("PASS ", name)


def make_dm(tmp: Path, data=None):
    path = tmp / "data.json"
    path.write_text(json.dumps(data or {"users": {}}), encoding="utf-8")
    dm = bot.DataManager(str(path))
    dm.CHAT_DIR = tmp / "chats"
    return dm


def test_chunking_200_members():
    members = [{"id": 1000 + i, "first_name": f"Member{i}", "username": f"user{i}"} for i in range(200)]
    chunks = bot._tag_all_batches("Welcome to {group_name}! {mention} sab aao", members, "My Group")
    check("multiple messages", len(chunks) > 1, len(chunks))
    check("each <= 4096", all(len(c) <= 4096 for c in chunks), [len(c) for c in chunks])
    joined = "\n".join(chunks)
    for i in range(200):
        check(f"member {i} mentioned once", joined.count(f"tg://user?id={1000 + i}") == 1)
    check("template prefix present", chunks[0].startswith("Welcome to My Group!"))
    check("member_count resolves", "{member_count}" not in joined)


def test_chunking_no_placeholder_prefix_and_plain():
    members = [{"id": 42, "first_name": "Asha", "username": "asha"}]
    chunks = bot._tag_all_batches("Hello group", members, "G")
    check("plain template prefixes tg mention (never @text)",
          chunks[0].startswith('<a href="tg://user?id=42">Asha</a>'), chunks)
    html_chunks = bot._tag_all_batches("<b>Hello</b>", members, "G")
    check("html template uses tg link prefix", 'href="tg://user?id=42"' in html_chunks[0], html_chunks)
    # NO-USERNAME members must still be real mentions via tg://user?id=.
    no_user = [
        {"id": 111, "first_name": "NoUserName", "username": ""},
        {"id": 333, "first_name": "", "username": ""},
    ]
    plain = bot._tag_all_batches("Namaste sabko!", no_user, "G")[0]
    check("no-username member mentioned by id link", '<a href="tg://user?id=111">NoUserName</a>' in plain, plain)
    check("nameless member mentioned by bare id link", '<a href="tg://user?id=333">333</a>' in plain, plain)
    check("no bare @text mentions", "@" not in plain.split("\n\n")[0], plain)


def test_sync_merges_and_hash_never_leaks():
    with tempfile.TemporaryDirectory() as td:
        dm = make_dm(Path(td), {
            "users": {},
            "groups": {"-1001": {"group_id": -1001, "business": {"name": "G"}, "settings": {}, "member_ids": ["111"]}},
            "mtproto": {"api_id": 12345, "api_hash": "supersecret-hash-value"},
        })
        public = dm.get_mtproto_config()
        check("public config hides hash", "supersecret" not in json.dumps(public))
        check("has_hash true", public["has_hash"] is True)
        # Blank save must NOT clear the hash (partial-save pattern).
        dm.save_mtproto_config(12345, "")
        check("blank hash keeps saved", dm.get_mtproto_config()["has_hash"] is True)
        dm.save_mtproto_config(999, "newsecret")
        check("api_id updated", dm.get_mtproto_config()["api_id"] == 999)
        check("new hash stored server-side only", "newsecret" not in json.dumps(dm.get_mtproto_config()))

        original_dm, original_fn, original_token = bot.dm, bot._mtproto_participants, bot.TELEGRAM_TOKEN
        original_run = bot._run_bot_coro
        bot.dm = dm
        try:
            async def fake_participants(api_id, api_hash, bot_token, chat_id):
                check("sync uses configured api_id", api_id == 999)
                check("sync uses server hash", api_hash == "newsecret")
                check("bot token server-side only", bot_token == "FAKE_TOKEN")
                return [
                    {"id": 111, "first_name": "Old", "last_name": "", "username": "old"},
                    {"id": 222, "first_name": "New", "last_name": "User", "username": "newuser"},
                    {"id": 333, "first_name": "Botty", "last_name": "", "username": "somebot"},
                ]

            def fake_run(coro, timeout=45):
                return asyncio.run(coro)

            bot._mtproto_participants = fake_participants
            bot.TELEGRAM_TOKEN = "FAKE_TOKEN"
            bot._run_bot_coro = fake_run
            result = bot._sync_group_members(1, -1001)
            check("sync ok", result.get("ok") is True, result)
            check("all humans fetched", result["synced"] == 3, result)
            check("only genuinely new added", result["added"] == 2, result)  # 222 + 333; 111 already known
            check("identity recorded", "222" in dm.data["users"] and dm.data["users"]["222"]["first_name"] == "New User")
            check("member_ids unioned", set(dm.get_group(-1001)["member_ids"]) == {"111", "222", "333"})

            # Unconfigured -> 400
            dm.data["mtproto"] = {"api_id": 0, "api_hash": ""}
            refused = bot._sync_group_members(1, -1001)
            check("unconfigured refused 400", refused.get("code") == 400, refused)
            # Unknown group -> 404
            dm.data["mtproto"] = {"api_id": 9, "api_hash": "x"}
            missing = bot._sync_group_members(1, -4242)
            check("unknown group 404", missing.get("code") == 404, missing)
        finally:
            bot.dm, bot._mtproto_participants, bot.TELEGRAM_TOKEN, bot._run_bot_coro = (
                original_dm, original_fn, original_token, original_run)


def test_tagall_button_url_and_send():
    with tempfile.TemporaryDirectory() as td:
        dm = make_dm(Path(td), {
            "users": {},
            "groups": {"-2002": {"group_id": -2002, "business": {"name": "Live G"}, "settings": {},
                                  "member_ids": ["501", "502"],
                                  "known_members": {"501": {"id": 501, "first_name": "Asha", "username": "asha", "is_bot": False}}}},
        })
        original_dm, original_app = bot.dm, bot.BOT_APP
        sent = []

        class FakeBot:
            id = 999
            username = "IshaniSharmabot"

            async def get_me(self):
                return SimpleNamespace(id=999, username="IshaniSharmabot")

            async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
                sent.append((chat_id, text, reply_markup))
                return SimpleNamespace(message_id=len(sent))

        def fake_run(coro, timeout=45):
            return asyncio.run(coro)

        original_run = bot._run_bot_coro
        bot.dm = dm
        bot.BOT_APP = SimpleNamespace(bot=FakeBot())
        bot._run_bot_coro = fake_run
        try:
            result = bot._broadcast_group_mentions_async(1, -2002, "Hello {mention}", "", "")
            # Note: the async fn itself runs via _run_bot_coro in endpoints; call directly via asyncio.
        except Exception:
            pass
        finally:
            bot.dm, bot.BOT_APP, bot._run_bot_coro = original_dm, original_app, original_run

        # Direct coroutine run (no _run_bot_coro indirection).
        bot.dm = dm
        bot.BOT_APP = SimpleNamespace(bot=FakeBot())
        try:
            result = asyncio.run(bot._broadcast_group_mentions_async(1, -2002, "Hello {mention}", "", ""))
        finally:
            bot.dm, bot.BOT_APP = original_dm, original_app
        check("tag-all ok", result.get("ok") is True, result)
        check("both members tagged", result["tagged"] == 2, result)
        check("url is bot deep link", result["button_url"] == "https://t.me/IshaniSharmabot?start=welcome_2002", result)
        check("button deep link in keyboard", sent and "welcome_2002" in str(sent[0][2]))


def main():
    test_chunking_200_members()
    test_chunking_no_placeholder_prefix_and_plain()
    test_sync_merges_and_hash_never_leaks()
    test_tagall_button_url_and_send()
    print("ALL TAGALL/MTPROTO CHECKS PASSED")


if __name__ == "__main__":
    main()
