# ishani-bot single image: Python bot + Node runtime for the Next.js dashboard.
# Fixes the Railway deploy where the Python-only container had no Node, so
# _start_dashboard() printed "Node.js missing" and "/" returned 503 forever.
#
# Build (Railway auto-detects this Dockerfile):
#   docker build -t ishani-bot .
# Run:
#   docker run -e TELEGRAM_TOKEN=... -e ADMIN_ID=... -e PORT=8080 ishani-bot

# ---- Stage 1: build the dashboard (standalone output) ----
FROM node:20-slim AS dashboard-build
WORKDIR /build/dashboard
COPY dashboard/package.json dashboard/package-lock.json* ./
RUN npm ci --include=dev || npm install --include=dev
COPY dashboard/ ./
# API_BACKEND_URL is read at runtime by the bot-launched server, so the
# build does not need it; the placeholder is only for build-time prerender.
ENV API_BACKEND_URL=http://127.0.0.1:8080
RUN npm run build

# ---- Stage 2: runtime (Python + Node, no npm needed at runtime) ----
FROM python:3.11-slim AS runtime

# Node runtime ONLY (for `next start`); browsers/tools not needed.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/* \
    && node --version && npm --version

WORKDIR /app

# Python deps first (layer cache), then app code.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY bot.py chat_engine.py group_chat.py user_chat.py mongo_store.py mongo_logger.py ./
COPY dashboard/package.json dashboard/next.config.mjs ./dashboard/
COPY persona.json ./

# Dashboard standalone build + static assets (repo .gitignore excludes them
# from git, so they must come from this build, not from the checkout).
# LAYOUT MATTERS: Next standalone serves /_next/static from <cwd>/.next/static,
# so the standalone server must sit at the dashboard ROOT with .next/static
# next to it. (Previous layout put standalone in .next/standalone/ while
# static stayed in .next/static/ -> CSS/JS 404 on Render.)
COPY --from=dashboard-build /build/dashboard/.next/standalone ./dashboard/
COPY --from=dashboard-build /build/dashboard/.next/static ./dashboard/.next/static
# NOTE: dashboard/public does not exist in this repo — do not COPY it.

# Railway/Render inject PORT; bot.py reads PORT/WEB_PORT (default 8080).
# The dashboard runs internally on DASHBOARD_PORT and is proxied by bot.py.
ENV PYTHONUNBUFFERED=1 \
    DASHBOARD_PORT=3000 \
    NODE_ENV=production

EXPOSE 8080
CMD ["python", "bot.py"]
