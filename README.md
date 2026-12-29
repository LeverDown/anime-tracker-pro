<div align="center">
  <h1>🌟 Anime Tracker Pro (AniHub)</h1>
  <p><i>A full-stack anime tracking, personalized discovery, backlog intelligence, and real-time broadcast alert platform.</i></p>

  <img src="https://img.shields.io/badge/Next.js_16-black?style=for-the-badge&logo=next.js&logoColor=white" alt="Next.js 16" />
  <img src="https://img.shields.io/badge/React_19-20232A?style=for-the-badge&logo=react&logoColor=61DAFB" alt="React 19" />
  <img src="https://img.shields.io/badge/TypeScript-007ACC?style=for-the-badge&logo=typescript&logoColor=white" alt="TypeScript" />
  <img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/PostgreSQL_15-316192?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL 15" />
  <img src="https://img.shields.io/badge/Redis_7-DC382D?style=for-the-badge&logo=redis&logoColor=white" alt="Redis 7" />
  <img src="https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker" />
</div>

---

## 📖 Overview

**Anime Tracker Pro (`AniHub`)** is a decoupled, 5-service full-stack application built with **Next.js 16**, **FastAPI**, **PostgreSQL 15**, **Redis 7**, and an **ARQ** background worker. It combines library management across AniList and MyAnimeList ID spaces with distributed API rate limiting, precomputed recommendations, real-time Server-Sent Events (SSE) airing notifications, and an interactive Backlog Roulette dashboard.

---

## ✨ Key Features

- 🧠 **Precomputed Content-Based Recommendations**
  An ARQ background task (`compute_user_genre_weights`) computes weighted genre vectors from your collection statuses, drop reasons, and scores—storing them in PostgreSQL and a 24-hour Redis hot cache for O(1) recommendation lookups with prequel-awareness filtering.
- 🎲 **Backlog Manager & Neural Roulette**
  Manage your `Plan to Watch` queue with live watch-rate estimation (`eps/day`), temporal debt/threat metrics, genre-filtered random selection (`NeuralRoulette`), one-click `WATCHING` status uplinks, and cross-tab React Query cache synchronization.
- 🔔 **Real-Time Airing Schedule & SSE Alerts**
  Localized daily/weekly broadcast schedules fetched from AniList GraphQL with automatic Jikan v4 fallback. A 1-minute ARQ cron checks upcoming episodes, deduplicates notifications via pipelined Redis `SETNX`, and streams live alerts over Redis Pub/Sub and SSE (`/api/events/alerts`) to the navbar `AiringBellPanel`.
- 🔄 **Multi-Source Imports & ID Reconciliation**
  Import libraries from **MAL XML**, **AniList GraphQL sync**, or **AnimeSchedule JSON**. A 4-stage `id_mapping_service` (local DB lookup, `idMal` query, title search, and `difflib` fuzzy matching ≥ 0.85) reconciles MAL ↔ AniList IDs, while `series_grouper` walks `PREQUEL`/`SEQUEL`/`PARENT` graphs to assign canonical franchise `series_name` values.
- 🔐 **Hardened Dual-Token JWT Authentication**
  `HttpOnly`, `SameSite=Lax` access (15 min) and refresh (7 day) cookies validated both in FastAPI and in Next.js (`src/proxy.ts` via `jose`), paired with Redis logout token blocklists, `slowapi` per-IP rate limiting, transparent SHA-256 → `bcrypt` password rehashing, and an Axios 401 silent-refresh retry queue.
- 🎨 **Dynamic Theme & Atmosphere Customization**
  Per-user accent color presets, uploaded profile/banner/atmosphere backgrounds (up to 5 MB), and an allowlisted Next.js image proxy (`/api/proxy/image`) to bypass third-party CDN hotlink restrictions.

---

## 🛠️ Architecture & Tech Stack

### Services (`docker-compose.yml`)
1. **`frontend`** — Next.js 16 (App Router + Turbopack), React 19, TypeScript 5 (`:3000`)
2. **`backend`** — FastAPI + Uvicorn with self-healing Alembic lifespan migrations (`:8000`)
3. **`worker`** — ARQ async worker (`core.worker.WorkerSettings`) for metadata enrichment, genre weighting, seasonal cache warming, and episode-alert crons
4. **`db`** — PostgreSQL 15 (`:5432`) with persistent volume `postgres_data`
5. **`redis`** — Redis 7 (`:6379`) powering response caching, distributed `ZSET` rate limiting (85 req/60s), token blocklists, ARQ queues, and SSE Pub/Sub

### Core Stack
- **Frontend:** Next.js 16.2, React 19, TypeScript, TanStack React Query v5, Axios, `jose`, Framer Motion, Lucide React, Tailwind CSS v4 + CSS Modules, `@sentry/nextjs`
- **Backend:** FastAPI, SQLAlchemy 2.0, Alembic (17 migrations), Pydantic v2, `httpx`, `arq`, `redis` (`hiredis`), `PyJWT`, `bcrypt`, `slowapi`, `sentry-sdk`
- **Database Tables:** `users`, `anime`, `user_anime_list`, `id_mapping`, `provider_cache`, `watch_history`
- **External APIs:** AniList GraphQL API (primary) + Jikan v4 REST API (fallback)

---

## 🚀 Getting Started

### Option 1: Docker Compose (Recommended)

1. Copy the root environment template and set your credentials (`POSTGRES_PASSWORD`, `JWT_SECRET`, etc.):
   ```powershell
   copy .env.example .env
   ```
   *(Make sure `DATABASE_URL` uses `@db:5432` and `REDIS_URL=redis://redis:6379/0` for Docker networking.)*

2. Build and start all 5 containers:
   ```powershell
   docker compose up --build
   ```
   - **Frontend:** `http://localhost:3000`
   - **Backend API:** `http://localhost:8000` (Swagger docs at `http://localhost:8000/docs`, health check at `http://localhost:8000/health`)
   - For production builds, use `docker-compose.prod.yml`.

---

### Option 2: Local Setup Without Docker (Windows PowerShell)

Running outside Docker requires **PostgreSQL 15+** and **Redis 7+** running locally on `localhost:5432` and `localhost:6379` (for example via PostgreSQL for Windows + Redis in WSL2 or Memurai), since the backend pings Redis on startup.

#### 1. Create Local Environment Files
Keep the root `.env` for Docker and create two local-only env files:

- **`backend/.env`** (loaded by `backend/main.py` before the root `.env`):
  ```env
  DATABASE_URL=postgresql://user:your_password@localhost:5432/roninhub
  REDIS_URL=redis://localhost:6379/0
  JWT_SECRET=<same_secret_as_root_.env>
  ENVIRONMENT=development
  ```
- **`frontend/.env.local`** (required so `src/proxy.ts` and SSR `src/lib/axios.ts` don't fall back to missing secrets or `http://backend:8000/api`):
  ```env
  NEXT_PUBLIC_API_URL=http://localhost:8000/api
  INTERNAL_API_URL=http://localhost:8000/api
  JWT_SECRET=<exact_same_secret_as_backend/.env>
  ```

#### 2. Install Dependencies (if not already installed)
```powershell
# Backend virtual environment (from repo root)
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r backend\requirements.txt

# Frontend packages
cd frontend
npm install
```

#### 3. Start Backend, Worker, and Frontend (3 Terminals)

**Terminal 1 — FastAPI Backend** *(Alembic migrations run automatically on startup)*:
```powershell
cd backend
..\venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

**Terminal 2 — ARQ Background Worker** *(export `backend/.env` first because `core/worker.py` does not call `load_dotenv()`)*:
```powershell
cd backend
Get-Content .env | ForEach-Object {
  if ($_ -match '^([^#=]+)=(.*)$') {
    [Environment]::SetEnvironmentVariable($matches[1].Trim(), $matches[2].Trim(), 'Process')
  }
}
..\venv\Scripts\arq.exe core.worker.WorkerSettings
```

**Terminal 3 — Next.js Frontend**:
```powershell
cd frontend
npm run dev
```

---

## 🧪 Tests & Quality Checks

### Backend (`pytest`)
Tests in `backend/tests/test_worker.py` validate the 15-minute airing alert window and Redis `SETNX` pipeline deduplication:
```powershell
cd backend
..\venv\Scripts\pytest.exe
```

### Frontend (TypeScript & ESLint)
```powershell
cd frontend
npx tsc --noEmit
npm run lint
```

---

<div align="center">
  <p>Built with ❤️</p>
</div>
