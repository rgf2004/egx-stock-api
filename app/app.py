import os
import re
import secrets
import time
from datetime import timedelta
from pathlib import Path
from threading import Lock

from datetime import date, datetime, timezone

from flask import Flask, Response, abort, jsonify, redirect, render_template, url_for
from cachetools import cached, TTLCache

from signup import bp as signup_bp
import access
import status
import log_redaction

from sources import (  # noqa: F401  (re-exported so tests can patch them here)
    fetch_tradingview_listing,
    fetch_tradingview_quote,
    fetch_stock_data_with_suffix,
    find_cairo_ticker_via_yf_search,
)

app = Flask(__name__)
# Sessions (sign-in). Set SECRET_KEY in production so sign-ins survive restarts;
# without it a random key is generated at startup and everyone is signed out
# whenever the app restarts. Set SESSION_COOKIE_SECURE=1 behind HTTPS.
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)
app.register_blueprint(signup_bp)
log_redaction.install(app)  # never log API keys
access.init_app(app)  # API key checks and rate limits on the price endpoints


# Where privacy/terms readers (and Google's add-on review) can reach us. Must be a
# working mailbox; override with the CONTACT_EMAIL environment variable.
CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "contactus@stocks.one23.fyi")
LEGAL_UPDATED = "2026-12-18"


@app.context_processor
def legal_context():
    return {"contact_email": CONTACT_EMAIL}


@app.context_processor
def static_helpers():
    def static_v(filename):
        """Static file URL with a version (file mtime), so browsers never keep a
        stale stylesheet or script after a change or a deploy."""
        try:
            version = int((Path(app.static_folder) / filename).stat().st_mtime)
        except OSError:
            version = 0
        return url_for("static", filename=filename, v=version)

    return {"static_v": static_v}
app.json.sort_keys = False  # keep QUOTE_FIELDS order in JSON output

# Cache with a TTL of 60 seconds and a max size of 1024
cache = TTLCache(maxsize=1024, ttl=60)
cache_lock = Lock()

# The list of EGX stocks changes rarely, so keep it for hours. It is fetched on
# demand (first request after it expires), never by a background job, and a
# failed fetch is not cached.
LISTING_TTL = 6 * 3600
_listing = {"stocks": None, "expires": 0.0}
_listing_lock = Lock()


_ARABIC = re.compile(r"[\u0600-\u06FF]")


def _add_arabic_names(stocks):
    """Adds "name_ar" (None when TradingView has no Arabic name for the stock)."""
    try:
        arabic = {s["ticker"]: s["name"] for s in fetch_tradingview_listing("ar") or []}
    except Exception:
        arabic = {}
    return [
        {**s, "name_ar": arabic[s["ticker"]] if _ARABIC.search(arabic.get(s["ticker"], "")) else None}
        for s in stocks
    ]


def get_stock_list():
    """[{"ticker", "name"}, ...] sorted by ticker, or [] if upstream is unavailable."""
    with _listing_lock:
        if _listing["stocks"] and time.monotonic() < _listing["expires"]:
            return _listing["stocks"]
        stocks = fetch_tradingview_listing("en")
        if stocks:
            stocks = _add_arabic_names(stocks)
            _listing["stocks"] = stocks
            _listing["expires"] = time.monotonic() + LISTING_TTL
            return stocks
        return _listing["stocks"] or []  # serve a stale list rather than nothing


# A ticker (ABUK) or an ISIN (EGS...): letters and digits only. Anything else is
# rejected before it can reach Yahoo, so random input cannot bypass the cache
# and cost two upstream requests per call.
TICKER_RE = re.compile(r'^[A-Za-z0-9]{1,12}$')

QUOTE_FIELDS = (
    "ticker", "name", "price", "change", "change_pct", "open", "high", "low",
    "volume", "currency", "delayed_minutes", "updated",
)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _price_only_quote(ticker, price):
    """Quote for sources that only give a closing price (Yahoo fallback)."""
    quote = dict.fromkeys(QUOTE_FIELDS)
    quote.update(ticker=ticker, price=round(float(price), 2), updated=_now())
    return quote


@cached(cache, lock=cache_lock)
def get_quote_for_ticker(ticker):
    """
    Main logic to fetch a stock quote (a dict of QUOTE_FIELDS), or None.
    1. Tries TradingView (15-minute delayed, full quote).
    2. Falls back to Yahoo with the .CA suffix (end-of-day, price only).
    3. If that fails, uses Yahoo search to find the correct symbol on CAI exchange.
    Results are cached.
    """
    upper_ticker = ticker.upper()
    symbol_with_ca = f"{upper_ticker}.CA"

    # 1. TradingView has intraday EGX data; Yahoo is end-of-day only
    quote = fetch_tradingview_quote(upper_ticker)
    if quote is not None:
        status.record("tradingview")
        return {"ticker": upper_ticker, **quote, "updated": _now()}

    # 2. Fall back to Yahoo with .CA first as it's for EGX stocks
    price = fetch_stock_data_with_suffix(symbol_with_ca)
    if price is not None:
        status.record("yahoo")
        return _price_only_quote(upper_ticker, price)

    # 3. If no data, try to find the correct symbol via yf.Search
    found_symbol = find_cairo_ticker_via_yf_search(upper_ticker)
    if found_symbol:
        price_from_search = fetch_stock_data_with_suffix(found_symbol)
        if price_from_search is not None:
            status.record("yahoo")
            return _price_only_quote(upper_ticker, price_from_search)

    # 4. If all attempts fail, return None
    return None


def get_price_for_ticker(ticker):
    """Latest price as a string (e.g. "85.5"), or None."""
    quote = get_quote_for_ticker(ticker)
    return str(quote["price"]) if quote else None


@app.route('/')
def home():
    return render_template('index.html')

@app.route('/health')
def health():
    """Liveness for uptime monitors: never calls upstream or the database."""
    return jsonify(status="ok")


@app.route('/status')
def data_status():
    """Which source served the latest real lookups (no upstream calls here)."""
    return jsonify(status.snapshot())


@app.route('/EGX/<ticker>')
def get_stock_price(ticker):
    if not TICKER_RE.fullmatch(ticker):
        return "No Data Found", 404
    try:
        price = get_price_for_ticker(ticker)
        if price:
            return price
        else:
            return "No Data Found", 404
    except Exception as e:
        return "An error occurred while fetching data.", 500

@app.route('/EGX/<ticker>.json')
def get_stock_quote(ticker):
    if not TICKER_RE.fullmatch(ticker):
        return jsonify(error="No Data Found"), 404
    try:
        quote = get_quote_for_ticker(ticker)
    except Exception:
        return jsonify(error="An error occurred while fetching data."), 500
    if not quote:
        return jsonify(error="No Data Found"), 404
    return jsonify({field: quote[field] for field in QUOTE_FIELDS})


@app.route('/EGX/<ticker>/<field>')
def get_stock_field(ticker, field):
    """One quote field as plain text, handy for IMPORTDATA / WEBSERVICE."""
    if not TICKER_RE.fullmatch(ticker) or field not in QUOTE_FIELDS:
        return "No Data Found", 404
    try:
        quote = get_quote_for_ticker(ticker)
    except Exception:
        return "An error occurred while fetching data.", 500
    if not quote or quote[field] is None:
        return "No Data Found", 404
    return str(quote[field])


SITE = "https://stocks.one23.fyi"


@app.route('/stocks')
def stock_index():
    stocks = get_stock_list()
    return render_template('stocks.html', stocks=stocks), (200 if stocks else 503)


@app.route('/stocks/<ticker>')
def stock_page(ticker):
    if not TICKER_RE.fullmatch(ticker):
        abort(404)
    # Only real EGX tickers reach the quote lookup, so crawlers and random URLs
    # cannot trigger upstream calls.
    stocks = get_stock_list()
    if not stocks:
        return render_template('stock_unavailable.html'), 503
    by_ticker = {s["ticker"]: s for s in stocks}
    upper = ticker.upper()
    if upper not in by_ticker:
        abort(404)
    if ticker != upper:
        return redirect(url_for('stock_page', ticker=upper), code=301)
    try:
        quote = get_quote_for_ticker(upper)
    except Exception:
        quote = None
    return render_template('stock.html', ticker=upper, stock=by_ticker[upper], quote=quote, site=SITE)


@app.route('/stock/<ticker>')
def legacy_stock_page(ticker):
    """Old URL of the stock page; kept as a permanent redirect."""
    if not TICKER_RE.fullmatch(ticker):
        abort(404)
    return redirect(url_for('stock_page', ticker=ticker.upper()), code=301)


@app.route('/EGX')
@app.route('/EGX/')
def egx_root():
    """The data API lives under /EGX/<ticker>; people who trim the URL get the index."""
    return redirect(url_for('stock_index'), code=301)


@app.route('/privacy')
def privacy():
    return render_template('privacy.html', updated=LEGAL_UPDATED, site=SITE)


@app.route('/terms')
def terms():
    return render_template('terms.html', updated=LEGAL_UPDATED, site=SITE)


@app.route('/sitemap.xml')
def sitemap():
    today = date.today().isoformat()
    paths = ['/', '/stocks', '/privacy', '/terms'] + [f"/stocks/{s['ticker']}" for s in get_stock_list()]
    urls = ''.join(f'  <url><loc>{SITE}{p}</loc><lastmod>{today}</lastmod></url>\n' for p in paths)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + urls +
        '</urlset>\n'
    )
    return Response(xml, mimetype='application/xml')

@app.route('/google06da84292227ed11.html')
def google_verification_1():
    return render_template('google06da84292227ed11.html')

@app.route('/googlef7033425e346341c.html')
def google_verification_2():
    return render_template('googlef7033425e346341c.html')

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)

