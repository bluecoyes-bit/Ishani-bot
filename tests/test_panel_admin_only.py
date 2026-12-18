import asyncio
import os
import sys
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


class FakeHandler(bot.ConfigPageHandler):
    def __init__(self, client_ip):
        self.headers = {}
        self.client_address = (client_ip, 12345)
        self.path = "/api/groups"


def test_auth_lockdown():
    handler = FakeHandler("127.0.0.1")
    check("localhost no-token = master (env ADMIN_ID)",
          handler._auth() is not None and handler._auth()["user_id"] == bot.ADMIN_ID)
    check("localhost check", handler._is_local_request() is True)

    remote = FakeHandler("203.0.113.9")
    check("remote no-token denied", remote._auth() is None)
    check("remote is not local", remote._is_local_request() is False)

    # Railway/Render: TCP peer is loopback (edge proxy) but X-Forwarded-For
    # carries the real remote client — must NOT get the no-token shortcut.
    proxied = FakeHandler("127.0.0.1")
    proxied.headers = {"X-Forwarded-For": "203.0.113.9"}
    check("proxied remote denied without token", proxied._auth() is None)
    check("proxied remote not local", proxied._is_local_request() is False)
    proxied_local = FakeHandler("127.0.0.1")
    proxied_local.headers = {"X-Forwarded-For": "127.0.0.1"}
    check("proxied loopback still local", proxied_local._is_local_request() is True)

    # Owner token (issued to a group owner) must be rejected now.
    bot.dm.data.setdefault("owners", {})["424242"] = {"role": "group", "status": "active"}
    owner_token = bot.dm.issue_web_token(424242)
    check("owner token issued internally", bool(owner_token))
    remote2 = FakeHandler("203.0.113.9")
    remote2.headers = {"Authorization": f"Bearer {owner_token}"}
    check("owner token rejected", remote2._auth() is None)

    # Master token still works from anywhere.
    master_token = bot.dm.issue_web_token(bot.ADMIN_ID)
    remote3 = FakeHandler("203.0.113.9")
    remote3.headers = {"Authorization": f"Bearer {master_token}"}
    session = remote3._auth()
    check("master token accepted", session is not None and session["user_id"] == bot.ADMIN_ID)

    # Env WEB_TOKEN works.
    original = bot.WEB_TOKEN
    try:
        bot.WEB_TOKEN = "env-secret-key"
        remote4 = FakeHandler("198.51.100.7")
        remote4.headers = {"Authorization": "Bearer env-secret-key"}
        check("env WEB_TOKEN accepted", remote4._auth() is not None)
        remote5 = FakeHandler("198.51.100.7")
        remote5.headers = {"Authorization": "Bearer wrong"}
        check("wrong token rejected", remote5._auth() is None)
    finally:
        bot.WEB_TOKEN = original


def test_web_token_command_admin_only():
    replies = []

    class FakeMessage:
        async def reply_text(self, text, **kwargs):
            replies.append(text)

    async def run(user_id):
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=user_id),
            effective_chat=SimpleNamespace(type="private"),
            effective_message=FakeMessage(),
        )
        await bot.web_token_command(update, SimpleNamespace())
        return replies[-1] if replies else ""

    owner_reply = asyncio.run(run(424242))
    check("non-admin denied token", "Sirf master admin" in owner_reply, owner_reply)
    admin_reply = asyncio.run(run(bot.ADMIN_ID))
    check("env admin gets token", "Dashboard token" in admin_reply and "<code>" in admin_reply)


def main():
    test_auth_lockdown()
    test_web_token_command_admin_only()
    print("ALL PANEL ADMIN-ONLY CHECKS PASSED")


if __name__ == "__main__":
    main()
