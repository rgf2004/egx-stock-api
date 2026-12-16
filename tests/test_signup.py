import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import pytest  # noqa: E402
from sqlalchemy import select  # noqa: E402

import app as appmod  # noqa: E402
import db  # noqa: E402
import keys  # noqa: E402


@pytest.fixture
def client():
    db.reset_db()
    assert db.init_db("sqlite://")
    keys.ip_limiter.clear()
    keys.email_limiter.clear()
    yield appmod.app.test_client()
    db.reset_db()


def signup(client, email="user@example.com", ip="1.2.3.4", **extra):
    return client.post(
        "/signup",
        data={"email": email, **extra},
        headers={"CF-Connecting-IP": ip},
    )


def all_keys():
    with db.session_scope() as s:
        return s.scalars(select(db.ApiKey)).all()


def test_signup_page_loads_noindex(client):
    r = client.get("/signup")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert 'name="email"' in html
    assert 'name="robots" content="noindex"' in html


def test_signup_issues_key_once_and_stores_only_hash(client):
    r = signup(client, "User@Example.com ")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert r.headers["Cache-Control"] == "no-store"
    key = next(w for w in html.replace("<", " ").replace(">", " ").split() if w.startswith("egx_"))
    stored = all_keys()
    assert len(stored) == 1
    assert stored[0].key_hash == keys.hash_key(key) and key not in stored[0].key_hash
    assert stored[0].prefix == key[:8]
    with db.session_scope() as s:
        user = s.scalar(select(db.User))
        assert user.email == "user@example.com" and user.verified_at is None


@pytest.mark.parametrize("bad", ["", "nope", "a@b", "a b@c.com", "x" * 250 + "@a.com"])
def test_invalid_email_rejected(client, bad):
    r = signup(client, bad)
    assert r.status_code == 400
    assert all_keys() == []


def test_resignup_adds_key_without_revoking_and_is_capped(client):
    for _ in range(keys.MAX_ACTIVE_KEYS_PER_EMAIL):
        assert signup(client).status_code == 200
    r = signup(client)
    assert r.status_code == 400
    stored = all_keys()
    assert len(stored) == keys.MAX_ACTIVE_KEYS_PER_EMAIL
    assert all(k.revoked_at is None for k in stored)


def test_signup_rate_limited_per_ip(client):
    for i in range(keys.SIGNUPS_PER_IP_PER_HOUR):
        assert signup(client, f"u{i}@example.com").status_code == 200
    assert signup(client, "extra@example.com").status_code == 429
    # a different client is unaffected
    assert signup(client, "other@example.com", ip="9.9.9.9").status_code == 200


def test_honeypot_blocks_bots(client):
    r = signup(client, website="http://spam")
    assert r.status_code == 400
    assert all_keys() == []


def test_signup_disabled_without_database(monkeypatch):
    db.reset_db()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    c = appmod.app.test_client()
    assert c.get("/signup").status_code == 200
    assert 'name="email"' not in c.get("/signup").get_data(as_text=True)
    assert signup(c).status_code == 503


def test_public_endpoints_work_without_database(monkeypatch):
    db.reset_db()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: None)
    monkeypatch.setattr(appmod, "fetch_stock_data_with_suffix", lambda s: 10.0)
    appmod.cache.clear()
    c = appmod.app.test_client()
    assert c.get("/EGX/ABUK").get_data(as_text=True) == "10.0"
    assert c.get("/").status_code == 200


def test_unreachable_database_does_not_break_signup_page(monkeypatch):
    db.reset_db()
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1:1/none")
    c = appmod.app.test_client()
    assert c.get("/signup").status_code == 200
    assert signup(c).status_code == 503


def test_home_page_still_uses_shared_stylesheet(client):
    assert "/static/style.css" in client.get("/").get_data(as_text=True)
    assert client.get("/static/style.css").status_code == 200
