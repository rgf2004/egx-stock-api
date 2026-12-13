"""Upstream price sources.

All access to third-party market data lives in this module so a different
(e.g. licensed) provider can be swapped in without touching the web layer.
"""
import requests
import yfinance as yf
from yfinance import Search

TV_SCAN_URL = "https://scanner.tradingview.com/egypt/scan"

def fetch_tradingview_price(ticker):
    """
    Fetch the latest EGX price from TradingView's public scanner (15-minute
    delayed). Yahoo only publishes end-of-day data for EGX, so this is the
    primary source. Returns None on any failure so callers can fall back.
    """
    try:
        r = requests.post(
            TV_SCAN_URL,
            json={"symbols": {"tickers": [f"EGX:{ticker}"]}, "columns": ["close"]},
            timeout=5,
        )
        r.raise_for_status()
        data = r.json().get("data") or []
        if data and data[0]["d"][0] is not None:
            return float(data[0]["d"][0])
    except Exception:
        return None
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
