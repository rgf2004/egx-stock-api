"""Upstream price sources.

All access to third-party market data lives in this module so a different
(e.g. licensed) provider can be swapped in without touching the web layer.
"""
import requests
import yfinance as yf
from yfinance import Search

TV_SCAN_URL = "https://scanner.tradingview.com/egypt/scan"

TV_COLUMNS = [
    "close", "change", "change_abs", "open", "high", "low", "volume",
    "name", "description", "currency", "update_mode",
]


def _num(value, digits=2):
    return round(float(value), digits) if value is not None else None


def _delay_minutes(update_mode):
    """TradingView reports e.g. 'delayed_streaming_900' (seconds) or 'streaming'."""
    if not update_mode:
        return None
    if update_mode.startswith("delayed"):
        tail = update_mode.rsplit("_", 1)[-1]
        return int(tail) // 60 if tail.isdigit() else None
    return 0


def fetch_tradingview_quote(ticker):
    """
    Fetch the latest EGX quote from TradingView's public scanner (15-minute
    delayed). Yahoo only publishes end-of-day data for EGX, so this is the
    primary source. Returns a dict, or None on any failure so callers can
    fall back.
    """
    try:
        r = requests.post(
            TV_SCAN_URL,
            json={"symbols": {"tickers": [f"EGX:{ticker}"]}, "columns": TV_COLUMNS},
            timeout=5,
        )
        r.raise_for_status()
        data = r.json().get("data") or []
        if not data:
            return None
        row = dict(zip(TV_COLUMNS, data[0]["d"]))
        if row["close"] is None:
            return None
        return {
            "name": row["description"],
            "price": _num(row["close"]),
            "change": _num(row["change_abs"]),
            "change_pct": _num(row["change"]),
            "open": _num(row["open"]),
            "high": _num(row["high"]),
            "low": _num(row["low"]),
            "volume": int(row["volume"]) if row["volume"] is not None else None,
            "currency": row["currency"],
            "delayed_minutes": _delay_minutes(row["update_mode"]),
        }
    except Exception:
        return None


def fetch_tradingview_listing(lang="en"):
    """
    All EGX stocks as a list of {"ticker", "name"} (one scanner call), or None
    on any failure. `lang` ("en" or "ar") picks the language of the names; Arabic
    names are missing for some stocks, where TradingView returns the English one.
    Used for the stock index and per-stock pages, and cached for hours by the caller.
    """
    try:
        r = requests.post(
            TV_SCAN_URL,
            json={
                "columns": ["name", "description", "type"],
                "range": [0, 1000],
                "options": {"lang": lang},
                "sort": {"sortBy": "name", "sortOrder": "asc"},
            },
            timeout=8,
        )
        r.raise_for_status()
        stocks = []
        for row in r.json().get("data") or []:
            ticker, name, kind = row["d"]
            if kind == "stock" and ticker and ticker.isalnum():
                stocks.append({"ticker": ticker.upper(), "name": name or ticker})
        return stocks or None
    except Exception:
        return None


def fetch_stock_data_with_suffix(symbol):
    """Helper function to fetch stock data for a given symbol."""
    try:
        stock = yf.Ticker(symbol)
        hist = stock.history(period="5d")
        if not hist.empty:
            return hist['Close'].iloc[-1]
    except Exception:
        # Catch exceptions from yfinance if the ticker is invalid
        return None
    return None

def find_cairo_ticker_via_yf_search(query):
    """
    Search Yahoo for an ISIN/Name and return the best ticker
    specifically from the Cairo Stock Exchange (CAI).
    """
    try:
        search = Search(query, max_results=10)

        # Filter the list for Egyptian exchange (CAI)
        cairo_results = [s for s in search.quotes if s.get('exchange') == 'CAI']

        if cairo_results:
            # Pick the symbol from the first valid Cairo result
            found_ticker = cairo_results[0]['symbol']
            return found_ticker

    except Exception:
        # Catch any exceptions during the search
        return None
    return None
