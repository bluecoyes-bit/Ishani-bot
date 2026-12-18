# Ishani Bot on Railway

Single service: Python bot + Next.js dashboard in one Docker image.
`bot.py` serves the API on `$PORT` (Railway injects it) and proxies the
dashboard UI from an internal Next.js server on port 3000.

## Why the website was blank (503)

The previous Python-only Railway image had **no Node.js**, so
`_start_dashboard()` printed `Dashboard not started: Node.js missing` and
every page request returned `503 Dashboard is starting or unavailable`,
while `/health` and the bot itself worked fine. The `Dockerfile` in this
repo fixes it: it builds the dashboard (standalone output) in a Node stage
and ships the Node **runtime** next to Python — no npm at runtime.

## Deploy steps

1. **Push this repo** (Railway builds from GitHub automatically).
2. **Set variables** in the service (Settings → Variables):
   - `TELEGRAM_TOKEN` — bot token
   - `ADMIN_ID` — your Telegram user id (master; only you get panel access)
   - `MONGODB_URI` — Atlas connection string
   - `MONGODB_DB` — e.g. `ai_model_chat_db` (optional; code has a default)
   - `WEB_TOKEN` — **strong random secret** you invent. This is your
     dashboard login: paste it once in the dashboard/API clients.
     (`PORT` is injected by Railway automatically — do not set it manually.)
3. **Networking → Generate domain** (if not already). Your site is
   `https://<service>.up.railway.app`.
4. Open the site. On first load the API returns `401` for remote browsers —
   that's the master-only lock working. Log in with your `WEB_TOKEN`
   (Authorization header / `?token=`), or run `/webtoken` in your private
   DM with the bot and use that token (issued only to `ADMIN_ID`).

## Notes

- **One replica only.** The bot uses long-polling; two instances with the
  same token conflict (`Conflict: terminated by other getUpdates`).
- **Health check:** point Railway/UptimeRobot at `/health`.
- **Local dev** still works without Docker: `python bot.py` auto-builds
  and starts the dashboard (Node required locally).
- Render works the same way: Dockerfile-based deploy + the same env vars
  (`PORT` is injected there too).
