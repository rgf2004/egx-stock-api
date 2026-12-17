"""Keep API keys out of the logs.

API keys are accepted in the query string (`?key=egx_...`) because Google
Sheets and Excel formulas cannot send headers, so the request line in gunicorn's
access log would contain the full key. Everything that is logged goes through
`redact()` first.

Gunicorn picks this up with `--logger-class log_redaction.RedactingLogger`;
the Flask/werkzeug loggers are covered by `install()`.
"""
import logging
import re

from gunicorn.glogging import Logger

REDACTED = "<redacted>"

# The value of key= / api_key= / apikey= in a query string or a form-style text.
_PARAM_RE = re.compile(r"(?i)\b(api[_-]?key|key)=([^&\s\"'#]*)")
# Any API key token wherever it appears (path, referer, error text, ...).
_TOKEN_RE = re.compile(r"egx_[A-Za-z0-9_\-]{8,}")


def redact(text):
    if not isinstance(text, str) or not text:
        return text
    text = _PARAM_RE.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
    return _TOKEN_RE.sub(f"egx_{REDACTED}", text)


class RedactingFilter(logging.Filter):
    """Rewrites each record so its final message is redacted."""

    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:
            return True
        clean = redact(message)
        if clean != message:
            record.msg = clean
            record.args = None
        # Tracebacks are formatted after filters run; format and redact them now
        # (Formatter reuses record.exc_text when it is already set).
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


_filter = RedactingFilter()


def _protect(logger):
    if _filter not in logger.filters:
        logger.addFilter(_filter)
    for handler in logger.handlers:
        if _filter not in handler.filters:
            handler.addFilter(_filter)


class RedactingLogger(Logger):
    """Gunicorn logger that redacts access and error log lines."""

    def setup(self, cfg):
        super().setup(cfg)
        _protect(self.access_log)
        _protect(self.error_log)


def install(app=None):
    """Protect the root, werkzeug and Flask app loggers (and their handlers)."""
    for logger in (logging.getLogger(), logging.getLogger("werkzeug"),
                   logging.getLogger("gunicorn.error"), logging.getLogger("gunicorn.access")):
        _protect(logger)
    if app is not None:
        _protect(app.logger)
