import asyncio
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


def make_dm(tmp: Path):
    path = tmp / "data.json"
    path.write_text(json.dumps({"users": {}}), encoding="utf-8")
    dm = bot.DataManager(str(path))
    dm.CHAT_DIR = tmp / "chats"
    return dm


class FakeBot:
    id = 999
    username = "IshaniSharmabot"
    blocked = {12}

    async def send_message(self, chat_id, text, **kwargs):
        if chat_id in self.blocked:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        return SimpleNamespace(message_id=7000 + int(chat_id) % 1000)


def test_broadcast_timeout_scales():
    check("small broadcast min 60s", bot._broadcast_timeout(0) == 60.0)
    check("94 users gets >170s", bot._broadcast_timeout(94) > 170, bot._broadcast_timeout(94))
    check("huge capped 900s", bot._broadcast_timeout(100000) == 900.0)


def test_user_broadcast_batched_mirror():
    with tempfile.TemporaryDirectory() as td:
        dm = make_dm(Path(td))
        original_dm, original_app = bot.dm, bot.BOT_APP
        saves = {"append": 0, "memory_only": 0, "save": 0}
        orig_append = dm.append_chat
        orig_memonly = dm.append_chat_memory_only
        orig_save = dm.save

        def counting_append(*a, **kw):
            saves["append"] += 1
            return orig_append(*a, **kw)

        def counting_memonly(*a, **kw):
            saves["memory_only"] += 1
            return orig_memonly(*a, **kw)

        def counting_save():
            saves["save"] += 1
            return orig_save()

        dm.append_chat = counting_append
        dm.append_chat_memory_only = counting_memonly
        dm.save = counting_save
        bot.dm = dm
        bot.BOT_APP = SimpleNamespace(bot=FakeBot())
        try:
            targets = [
                {"user_id": 10, "first_name": "Asha", "text": "hi Asha"},
                {"user_id": 11, "first_name": "Ravi", "text": "hi Ravi"},
                {"user_id": 12, "first_name": "Blocked", "text": "hi"},
            ]
            results = asyncio.run(bot._broadcast_users_async(1, targets))
        finally:
            bot.dm, bot.BOT_APP = original_dm, original_app
        check("results per target", len(results) == 3, results)
        check("2 delivered", sum(1 for r in results if r["ok"]) == 2, results)
        check("blocked recorded as failed", any(not r["ok"] and "blocked" in r["error"] for r in results), results)
        check("no per-user full append_chat", saves["append"] == 0, saves)
        check("batched memory-only mirror used", saves["memory_only"] == 2, saves)
        # record_broadcast's audit saves once + final save = 2 total (was ~94).
        check("bounded saves (audit + final)", saves["save"] <= 2, saves)
        check("broadcast log recorded",
              len(dm.data.get("broadcast_log") or []) == 1
              and dm.data["broadcast_log"][0]["sent"] == 2
              and dm.data["broadcast_log"][0]["failed"] == 1)


def main():
    test_broadcast_timeout_scales()
    test_user_broadcast_batched_mirror()
    print("ALL BROADCAST FLOW CHECKS PASSED")


if __name__ == "__main__":
    main()
