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
# Keys are shown as the first and last 4 characters after the "egx_" prefix
# (the same 4 characters the account page shows), so a log line can be matched
# to a key. That reveals 8 of 32 random characters (about 48 of 192 bits), which
# leaves the key unguessable. Anything shorter or not shaped like a key is
# fully masked.
_VISIBLE = 4
_MIN_BODY = 16

# The value of key= / api_key= / apikey= in a query string or a form-style text.
_PARAM_RE = re.compile(r"(?i)\b(api[_-]?key|key)=([^&\s\"'#]*)")
# Any API key token wherever it appears (path, referer, error text, ...).
_TOKEN_RE = re.compile(r"egx_[A-Za-z0-9_\-]{8,}")


# A token that was already masked (the filter runs on the logger and again on its
# handlers, so redact() must give the same result when applied twice).
_MASKED_RE = re.compile(r"^egx_[A-Za-z0-9_\-]{%d}\.\.\.[A-Za-z0-9_\-]{%d}$" % (_VISIBLE, _VISIBLE))


def mask_token(token):
    """egx_Q9mXk2...fG0h -> egx_Q9mX...fG0h; too short -> egx_<redacted>."""
    if _MASKED_RE.match(token) or token == f"egx_{REDACTED}":
        return token
    body = token[len("egx_"):]
    if len(body) >= _MIN_BODY:
        return f"egx_{body[:_VISIBLE]}...{body[-_VISIBLE:]}"
    return f"egx_{REDACTED}"


def _mask_value(value):
    if value == REDACTED:
        return value
    return mask_token(value) if value.startswith("egx_") else REDACTED


def redact(text):
    if not isinstance(text, str) or not text:
        return text
    text = _PARAM_RE.sub(lambda m: f"{m.group(1)}={_mask_value(m.group(2))}", text)
    return _TOKEN_RE.sub(lambda m: mask_token(m.group(0)), text)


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
