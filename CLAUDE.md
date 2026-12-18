# EGX Stock API

## Project Overview

This project is a Python-based web application that provides a simple API for fetching stock prices from the Egyptian Exchange (EGX).

**Core Technologies:**
- **Backend:** Python / Flask
- **Data Sources:** TradingView's public scanner (primary, ~15-minute delayed), `yfinance` / Yahoo Finance (fallback, end-of-day only)
- **Caching:** `cachetools` for in-memory, time-based caching
- **Deployment:** Docker, with a `docker-compose.yml` for local execution and a GitHub Actions workflow for automated builds and pushes to Docker Hub.

**Architecture:**
The Flask app lives in `app/app.py` (routes, caching, ticker validation). All upstream market-data access is isolated in `app/sources.py`, so a different provider can be swapped in there. Main endpoints:
- `/`: Serves an HTML page (`index.html`) with API documentation and usage examples.
- `/EGX/<ticker>`: The main API endpoint that returns the stock price for a given ticker (plain text; keep this format stable, existing sheets depend on it).
- `/EGX/<ticker>.json`: Full quote (name, price, change, change_pct, open, high, low, volume, currency, delayed_minutes, updated).
- `/EGX/<ticker>/<field>`: One quote field as plain text, for IMPORTDATA/WEBSERVICE.

A key architectural feature is the caching and lookup logic. For each request to `/EGX/<ticker>`:
1.  The ticker must match `^[A-Za-z0-9]{1,12}$`; anything else returns 404 without calling upstream.
2.  The result is stored in a time-based cache (`TTLCache`) for 60 seconds to minimize upstream calls.
3.  The app first asks TradingView's scanner (`EGX:<ticker>`).
4.  If that fails, it falls back to Yahoo with the `.CA` suffix (e.g., `ORWE.CA`), then to `yfinance.Search` to find the correct symbol on the Cairo exchange ('CAI').
5.  All three endpoints share one cached quote per ticker (`get_quote_for_ticker`). The Yahoo fallback fills only `price`; other fields are null. The plain endpoint returns the price as a string rounded to 2 decimals, or 404 "No Data Found".

Other routes: `/signup` (email + password + confirmation -> account and a first API key shown once), `/signin` (email + password), `/account` (list, create, revoke API keys), `/signout`. Passwords are hashed with PBKDF2 (`keys.PASSWORD_HASH_METHOD`); there is no password reset until email verification exists. Sessions are a signed cookie holding the user id; POSTs on `/account*` and `/signout` are CSRF-protected. Home-page links to these pages only appear when `DATABASE_URL` is set. Set `SECRET_KEY` (and `SESSION_COOKIE_SECURE=1` behind HTTPS) in production. API keys are optional for the price endpoints, but a `?key=` that is present must be valid: `app/access.py` answers 401 for an unknown, malformed or revoked key, applies per-IP (anonymous) and per-key hourly limits (429 with `Retry-After`/`X-RateLimit-*`), and counts keyed requests per day in `api_key_usage` (saved in batches without a background thread, shown on `/account`). If the database is unreachable, keyed requests fall back to anonymous and counts are retried later. `/health` is a liveness check for uptime monitors (no upstream or database calls); `/status` reports which source (TradingView or the Yahoo fallback) served the latest real lookups, kept by `app/status.py` from real requests only. URL scheme: `/EGX/...` is the data API (plain text/JSON, for sheets and code), `/stocks/...` are the human pages (`/EGX` redirects to `/stocks`, the old `/stock/<T>` redirects to `/stocks/<T>`). SEO pages: `/stocks` (index of all EGX stocks) and `/stocks/<TICKER>` (price, formulas, structured data). The ticker list comes from one TradingView scanner call (`sources.fetch_tradingview_listing`), cached 6 hours, fetched only on demand; tickers not in the list return 404 without any upstream quote call. Other routes: `/sitemap.xml` (lists these pages) and two Google Search Console verification pages.

## Building and Running

There are two primary ways to run this project: using Docker (recommended) or running it as a local Python script.

### Using Docker (Recommended)

This method uses `docker-compose` to build the image and run the container.

1.  **Build and Run the Container:**
    ```bash
    docker-compose up --build
    ```
2.  **Access the Application:**
    The API will be available at `http://localhost:5000`.

3.  **(Optional) Use a Custom Port:**
    You can set the `EXTERNAL_PORT` environment variable to run on a different port.
    ```bash
    export EXTERNAL_PORT=8080
    docker-compose up --build
    ```
    The API will then be available at `http://localhost:8080`.


### Local Python Environment

1.  **Install Dependencies:**
    Make sure you are in a virtual environment.
    ```bash
    pip install -r requirements.txt
    ```

2.  **Run the Application:**
    ```bash
    python app/app.py
    ```

3.  **Access the Application:**
    The API will be available at `http://localhost:5000`.

## Development Conventions

*   **Ticker Resolution:** The logic for finding stock data is centralized in the `get_price_for_ticker` function. It tries TradingView first, then Yahoo with the `.CA` suffix, then a `yf.Search` fallback.
*   **API keys:** `app/db.py` (SQLAlchemy models; PostgreSQL via `DATABASE_URL`, SQLite in tests), `app/keys.py` (key generation, hashing, signup limits), `app/signup.py` (routes, sessions, CSRF). Without `DATABASE_URL` (or if the DB is down) only `/signup` is unavailable; the price endpoints must never depend on the database. Never store raw keys; never commit credentials.
*   **Logging:** API keys arrive as `?key=egx_...`, so never log raw request lines or query strings. `app/log_redaction.py` masks `key=` values and `egx_...` tokens; gunicorn uses it through `--logger-class log_redaction.RedactingLogger` (see the Dockerfile) and `install()` covers the Flask/werkzeug loggers. Never log passwords, form bodies or cookies.
*   **Data sources:** Keep every call to a third-party data provider inside `app/sources.py`; `app.py` imports from it.
*   **Caching:** All data-fetching operations are cached for 60 seconds to improve performance and reduce load on upstream services. Any new data-fetching logic should be added within the cached `get_price_for_ticker` function.
*   **CI:** `.github/workflows/tests.yml` runs pytest on every PR and on `main`; Dependabot proposes weekly updates (pip, Docker base image, Actions). Workflow actions are pinned to commit SHAs (Dependabot updates them). The container runs as a non-root user.
*   **CI/CD:** The `.github/workflows/deploy_docker.yml` workflow is configured to automatically build and push a Docker image to Docker Hub whenever a new Git tag matching the pattern `v*.*.*` is created (it refuses tags whose commit is not on `main`). This process requires `DOCKER_USERNAME` and `DOCKER_PASSWORD` to be set as secrets in the GitHub repository.
*   **Styles and templates:** one hand-written RTL stylesheet, `app/static/style.css` (no external fonts or libraries). Every page extends `templates/layout.html` (top bar from `_nav.html`, `page_header`/`content`/`footer` blocks, `head` block for SEO tags). Use the existing `.card`, `.btn`, `.alert`, `.snippet` classes; copy buttons use `data-copy-target` handled by `static/app.js`. Check pages at 360-390px wide too.
*   **Python version:** the Docker image (`python:3.15-slim`) and the CI tests use the same Python; change them together, by hand (Dependabot is told not to bump `python`). SQLAlchemy 2.1 needs Python 3.11+. On an older local Python, run the tests in a container, e.g. `podman run --rm -v "$PWD":/src:ro python:3.15-slim sh -c 'cp -r /src /work && cd /work && pip install -q -r requirements.txt pytest && pytest -q'`.
*   **Sheets add-on:** `sheets-addon/` holds the Apps Script code for `=EGX(...)` (see its README); its logic tests run with `node --test sheets-addon/test/*.test.js` and in CI.
*   **Testing:** `pip install -r requirements.txt pytest && pytest` (tests in `tests/test_app.py`). Add tests for new behavior.
*   **Git workflow:** work on a feature branch and open a PR to `main`; do not commit directly to `main`.
