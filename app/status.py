"""Passive data-source status, learned only from real requests.

Nothing here calls an upstream provider. `record()` is called from the cached
quote lookup when an upstream answered, so /status shows which source served
the most recent real lookups.
"""
import threading
from datetime import datetime, timezone

_lock = threading.Lock()
_last = {"tradingview": None, "yahoo": None}
_started = datetime.now(timezone.utc)


def _iso(value):
    return value.isoformat(timespec="seconds") if value else None


def record(source):
    """source: 'tradingview' or 'yahoo' (the one that produced the answer)."""
    if source in _last:
        with _lock:
            _last[source] = datetime.now(timezone.utc)


def reset():
    with _lock:
        for k in _last:
            _last[k] = None


def snapshot():
    with _lock:
        tv, yahoo = _last["tradingview"], _last["yahoo"]
    if tv is None and yahoo is None:
        state = "unknown"      # no upstream lookups since the process started
    elif yahoo is not None and (tv is None or yahoo > tv):
        state = "degraded"     # the primary source did not answer the latest lookup
    else:
        state = "ok"
    return {
        "status": state,
        "primary_source": "tradingview",
        "last_tradingview_ok": _iso(tv),
        "last_fallback_used": _iso(yahoo),
        "started": _iso(_started),
    }
