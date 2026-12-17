import logging
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import pytest  # noqa: E402

import log_redaction  # noqa: E402
from log_redaction import redact  # noqa: E402

KEY = "egx_Q9mXk2LpA7vR4sT8uW1yZ3bC5dE6fG0h"
APP_DIR = Path(__file__).resolve().parent.parent / "app"


@pytest.mark.parametrize("text", [
    f'GET /EGX/ABUK?key={KEY} HTTP/1.1',
    f'GET /EGX/ABUK?x=1&key={KEY}&y=2 HTTP/1.1',
    f'GET /EGX/ABUK?KEY={KEY}',
    f'GET /EGX/ABUK?api_key={KEY}',
    f'GET /EGX/ABUK?key=%65gx_not-even-a-real-prefix',
    f'referer "https://stocks.one23.fyi/EGX/ABUK?key={KEY}"',
    f'user pasted {KEY} in a path /EGX/{KEY}',
])
def test_keys_are_removed(text):
    out = redact(text)
    assert KEY not in out
    assert "k2LpA7vR4sT8uW1y" not in out  # the middle is never logged
    assert "%65gx_not-even" not in out


def test_keys_show_only_first_and_last_four_characters():
    assert redact(f"GET /?key={KEY} HTTP/1.1") == "GET /?key=egx_Q9mX...fG0h HTTP/1.1"
    assert redact(f"token {KEY}") == "token egx_Q9mX...fG0h"


@pytest.mark.parametrize("text,expected", [
    ("GET /?key=egx_invalid HTTP/1.1", "GET /?key=egx_<redacted> HTTP/1.1"),   # too short to show parts
    ("GET /?key=hunter2 HTTP/1.1", "GET /?key=<redacted> HTTP/1.1"),           # not shaped like a key
    ("GET /?key= HTTP/1.1", "GET /?key=<redacted> HTTP/1.1"),
])
def test_short_or_unknown_values_are_fully_masked(text, expected):
    assert redact(text) == expected


@pytest.mark.parametrize("text", [
    f"GET /?key={KEY} HTTP/1.1", "GET /?key=egx_invalid HTTP/1.1", "GET /?key=hunter2 HTTP/1.1",
    f"a {KEY} b", "GET /?key= HTTP/1.1",
])
def test_redaction_is_idempotent(text):
    once = redact(text)
    assert redact(once) == once == redact(redact(once))


def test_other_parameters_are_kept():
    out = redact(f'GET /EGX/ABUK?x=1&key={KEY}&y=2 HTTP/1.1')
    assert out == 'GET /EGX/ABUK?x=1&key=egx_Q9mX...fG0h&y=2 HTTP/1.1'


@pytest.mark.parametrize("text", [
    'GET /EGX/ABUK HTTP/1.1', "", "monkey=banana is not our key param".replace("monkey", "donkey"),
])
def test_unrelated_text_is_unchanged(text):
    assert redact(text) == text


def test_non_strings_pass_through():
    assert redact(None) is None and redact(5) == 5


def _capture(logger_name):
    stream = []

    class Handler(logging.Handler):
        def emit(self, record):
            stream.append(self.format(record))

    logger = logging.getLogger(logger_name)
    handler = Handler()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    log_redaction._protect(logger)
    return logger, handler, stream


def test_filter_redacts_message_args_and_exceptions():
    logger, handler, stream = _capture("redaction-test")
    try:
        logger.info('request "GET /?key=%s" %s', KEY, 200)
        try:
            raise ValueError(f"bad key {KEY}")
        except ValueError:
            logger.exception("failed")
    finally:
        logger.removeHandler(handler)
    text = "\n".join(stream)
    assert KEY not in text and "k2LpA7vR4sT8uW1y" not in text
    assert "egx_Q9mX...fG0h" in text and "200" in text and "failed" in text


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_gunicorn_access_log_never_contains_the_key():
    """Run gunicorn exactly like the Dockerfile does and request with ?key=."""
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "gunicorn", "--bind", f"127.0.0.1:{port}",
         "--workers", "1", "--access-logfile", "-",
         "--logger-class", "log_redaction.RedactingLogger",
         "--access-logformat", '%(h)s "%(r)s" %(s)s "%(f)s"', "app:app"],
        cwd=APP_DIR, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1).read()
                break
            except Exception:
                time.sleep(0.25)
        else:
            pytest.fail("gunicorn did not start")
        req = urllib.request.Request(f"http://127.0.0.1:{port}/?x=1&key={KEY}",
                                     headers={"Referer": f"http://example.com/?key={KEY}"})
        assert urllib.request.urlopen(req, timeout=5).status == 200
    finally:
        proc.terminate()
        output = proc.communicate(timeout=15)[0]
    assert "x=1&key=egx_Q9mX...fG0h" in output  # the request was logged, key masked
    assert KEY not in output and "k2LpA7vR4sT8uW1y" not in output


def test_dockerfile_uses_the_redacting_logger():
    dockerfile = (APP_DIR.parent / "Dockerfile").read_text()
    assert "--logger-class" in dockerfile and "log_redaction.RedactingLogger" in dockerfile
