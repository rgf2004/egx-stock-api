import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import pytest  # noqa: E402
from sqlalchemy import select  # noqa: E402

import app as appmod  # noqa: E402
import db  # noqa: E402
import keys  # noqa: E402

PASSWORD = "correct horse battery"


@pytest.fixture
def client(monkeypatch):
    # cheap hashing keeps the suite fast; the production setting is the default
    monkeypatch.setattr(keys, "PASSWORD_HASH_METHOD", "pbkdf2:sha256:1000")
    db.reset_db()
    assert db.init_db("sqlite://")
    for limiter in (keys.ip_limiter, keys.email_limiter,
                    keys.login_ip_limiter, keys.login_pair_limiter):
        limiter.clear()
    yield appmod.app.test_client()
    db.reset_db()


def browser():
    """A fresh browser (no cookies) against the same app and database."""
    return appmod.app.test_client()


def post(c, path, ip="1.2.3.4", **data):
    return c.post(path, data=data, headers={"CF-Connecting-IP": ip})


def signup(c, email="user@example.com", password=PASSWORD, confirm=None, ip="1.2.3.4", **extra):
    return post(c, "/signup", ip=ip, email=email, password=password,
                confirm=password if confirm is None else confirm, **extra)


def signin(c, email="user@example.com", password=PASSWORD, ip="1.2.3.4"):
    return post(c, "/signin", ip=ip, email=email, password=password)


def extract_key(response):
    html = response.get_data(as_text=True)
    return next(w for w in html.replace("<", " ").replace(">", " ").split() if w.startswith("egx_"))


def csrf(c):
    html = c.get("/account").get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def all_keys():
    with db.session_scope() as s:
        return s.scalars(select(db.ApiKey)).all()


def key_row(raw):
    return next(k for k in all_keys() if k.key_hash == keys.hash_key(raw))


# ---- signup ---------------------------------------------------------------

def test_signup_page_loads_noindex(client):
    r = client.get("/signup")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert 'name="email"' in html and 'name="password"' in html and 'name="confirm"' in html
    assert 'name="robots" content="noindex"' in html


def test_signup_creates_account_key_and_signs_in(client):
    r = signup(client, "User@Example.com ")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    key = extract_key(r)
    stored = all_keys()
    assert len(stored) == 1 and stored[0].key_hash == keys.hash_key(key)
    assert key not in stored[0].key_hash and stored[0].prefix == key[:8]
    with db.session_scope() as s:
        user = s.scalar(select(db.User))
        assert user.email == "user@example.com" and user.verified_at is None
        assert user.password_hash != PASSWORD and PASSWORD not in user.password_hash
    assert client.get("/account").status_code == 200  # signed in


@pytest.mark.parametrize("bad", ["", "nope", "a@b", "a b@c.com", "x" * 250 + "@a.com"])
def test_invalid_email_rejected(client, bad):
    assert signup(client, bad).status_code == 400
    assert all_keys() == []


@pytest.mark.parametrize("pw", ["", "short", "1234567", "x" * 129])
def test_weak_password_rejected(client, pw):
    r = signup(client, password=pw)
    assert r.status_code == 400 and all_keys() == []


def test_password_equal_to_email_rejected(client):
    assert signup(client, "someone@example.com", password="someone@example.com").status_code == 400


def test_password_mismatch_rejected_and_email_kept(client):
    r = signup(client, confirm="different password")
    assert r.status_code == 400 and 'value="user@example.com"' in r.get_data(as_text=True)
    assert all_keys() == []


def test_existing_email_is_refused(client):
    assert signup(client).status_code == 200
    r = signup(browser(), password="another password!")
    assert r.status_code == 400 and len(all_keys()) == 1
    assert signin(browser(), password=PASSWORD).status_code == 302  # original password intact


def test_signup_rate_limited_per_ip(client):
    for i in range(keys.SIGNUPS_PER_IP_PER_HOUR):
        assert signup(browser(), f"u{i}@example.com").status_code == 200
    assert signup(browser(), "extra@example.com").status_code == 429
    assert signup(browser(), "other@example.com", ip="9.9.9.9").status_code == 200


def test_honeypot_blocks_bots(client):
    assert signup(client, website="http://spam").status_code == 400
    assert all_keys() == []


# ---- sign in / out --------------------------------------------------------

def test_signin_page_loads(client):
    html = client.get("/signin").get_data(as_text=True)
    assert 'name="email"' in html and 'name="password"' in html


def test_signin_with_email_and_password(client):
    signup(client)
    c = browser()
    assert c.get("/account").status_code == 302
    r = signin(c, " USER@example.com ")
    assert r.status_code == 302 and r.headers["Location"].endswith("/account")
    page = c.get("/account")
    assert page.status_code == 200 and page.headers["Cache-Control"] == "no-store"
    assert "user@example.com" in page.get_data(as_text=True)


@pytest.mark.parametrize("email,pw", [
    ("user@example.com", "wrong password!"),
    ("nobody@example.com", PASSWORD),
    ("", ""),
])
def test_signin_rejects_bad_credentials_with_same_message(client, email, pw):
    signup(client)
    c = browser()
    r = signin(c, email, pw)
    assert r.status_code == 401
    assert c.get("/account").status_code == 302
    assert ERR_MSG in r.get_data(as_text=True)


ERR_MSG = "البريد الإلكتروني أو كلمة المرور غير صحيحة"


def test_failed_logins_are_rate_limited_per_email_and_ip(client):
    signup(client)
    c = browser()
    for _ in range(keys.FAILED_LOGINS_PER_EMAIL_IP_PER_HOUR):
        assert signin(c, password="wrong password!").status_code == 401
    assert signin(c, password="wrong password!").status_code == 429
    assert signin(c).status_code == 429  # even the right password, from this IP
    assert signin(browser(), ip="8.8.8.8").status_code == 302  # others unaffected


def test_failed_logins_are_rate_limited_per_ip(client):
    for i in range(keys.FAILED_LOGINS_PER_IP_PER_HOUR):
        assert signin(browser(), f"user{i}@example.com", "x" * 10).status_code == 401
    assert signin(browser(), "another@example.com", "x" * 10).status_code == 429


def test_signout(client):
    signup(client)
    assert post(client, "/signout", csrf=csrf(client)).status_code == 302
    assert client.get("/account").status_code == 302


def test_signin_replaces_old_session(client):
    signup(client)
    c = browser()
    c.get("/signin")
    with c.session_transaction() as sess:
        sess["fixation"] = "yes"
    signin(c)
    with c.session_transaction() as sess:
        assert "fixation" not in sess and sess["user_id"]


# ---- account / keys -------------------------------------------------------

def test_account_requires_signin(client):
    r = browser().get("/account")
    assert r.status_code == 302 and "/signin" in r.headers["Location"]


def test_post_actions_need_csrf(client):
    key1 = extract_key(signup(client))
    assert post(client, "/signout").status_code == 400
    assert post(client, "/account/keys").status_code == 400
    assert post(client, "/account/keys", csrf="wrong").status_code == 400
    assert post(client, f"/account/keys/{key_row(key1).id}/revoke", csrf="wrong").status_code == 400
    assert len(all_keys()) == 1 and all_keys()[0].revoked_at is None


def test_account_lists_prefix_never_raw_key(client):
    key1 = extract_key(signup(client))
    html = client.get("/account").get_data(as_text=True)
    assert key1[:8] in html and key1 not in html


def test_create_additional_keys_up_to_cap(client):
    signup(client)
    created = []
    for _ in range(keys.MAX_ACTIVE_KEYS_PER_USER - 1):
        r = post(client, "/account/keys", csrf=csrf(client))
        assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
        created.append(extract_key(r))
    assert len(set(created)) == keys.MAX_ACTIVE_KEYS_PER_USER - 1
    assert post(client, "/account/keys", csrf=csrf(client)).status_code == 400
    assert len(all_keys()) == keys.MAX_ACTIVE_KEYS_PER_USER


def test_revoke_key_and_slot_is_freed(client):
    signup(client)
    for _ in range(keys.MAX_ACTIVE_KEYS_PER_USER - 1):
        post(client, "/account/keys", csrf=csrf(client))
    assert post(client, "/account/keys", csrf=csrf(client)).status_code == 400
    victim = all_keys()[0]
    r = post(client, f"/account/keys/{victim.id}/revoke", csrf=csrf(client))
    assert r.status_code == 302
    page = client.get("/account").get_data(as_text=True)
    assert "تم إلغاء المفتاح" in page and "ملغى" in page
    assert post(client, "/account/keys", csrf=csrf(client)).status_code == 200


def test_all_keys_can_be_revoked_and_recreated(client):
    key1 = extract_key(signup(client))
    assert post(client, f"/account/keys/{key_row(key1).id}/revoke", csrf=csrf(client)).status_code == 302
    assert all(k.revoked_at for k in all_keys())
    assert client.get("/account").status_code == 200  # account does not depend on keys
    assert post(client, "/account/keys", csrf=csrf(client)).status_code == 200


def test_cannot_revoke_another_users_key(client):
    signup(client)
    other = extract_key(signup(browser(), "other@example.com", ip="5.5.5.5"))
    r = post(client, f"/account/keys/{key_row(other).id}/revoke", csrf=csrf(client))
    assert r.status_code == 404 and key_row(other).revoked_at is None
    assert other[:8] not in client.get("/account").get_data(as_text=True)


# ---- availability ---------------------------------------------------------

def test_pages_disabled_without_database(monkeypatch):
    db.reset_db()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    c = browser()
    for path in ("/signup", "/signin"):
        r = c.get(path)
        assert r.status_code == 200 and 'name="email"' not in r.get_data(as_text=True)
    assert signup(c).status_code == 503
    assert signin(c).status_code == 503
    assert c.get("/account").status_code == 503


def test_public_endpoints_work_without_database(monkeypatch):
    db.reset_db()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: None)
    monkeypatch.setattr(appmod, "fetch_stock_data_with_suffix", lambda s: 10.0)
    appmod.cache.clear()
    c = browser()
    assert c.get("/EGX/ABUK").get_data(as_text=True) == "10.0"
    assert c.get("/").status_code == 200


def test_unreachable_database_does_not_break_pages(monkeypatch):
    db.reset_db()
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1:1/none")
    c = browser()
    assert c.get("/signup").status_code == 200
    assert signup(c).status_code == 503


# ---- home page ------------------------------------------------------------

def test_home_uses_shared_stylesheet(client):
    assert "/static/style.css" in client.get("/").get_data(as_text=True)
    assert client.get("/static/style.css").status_code == 200


def test_home_links_only_when_database_configured(client, monkeypatch):
    html = client.get("/").get_data(as_text=True)
    assert 'href="/signin"' in html and 'href="/signup"' in html
    db.reset_db()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    html = browser().get("/").get_data(as_text=True)
    assert 'href="/signin"' not in html and 'href="/signup"' not in html


def test_home_shows_account_links_when_signed_in(client):
    signup(client)
    html = client.get("/").get_data(as_text=True)
    assert 'href="/account"' in html and "تسجيل الخروج" in html
    assert 'href="/signin"' not in html


def test_static_assets_are_versioned(client):
    html = client.get("/").get_data(as_text=True)
    assert re.search(r'/static/style\.css\?v=\d+', html)
    assert re.search(r'/static/app\.js\?v=\d+', html)
    assert client.get("/static/style.css?v=123").status_code == 200


def test_signup_page_shows_privacy_note(client):
    assert 'id="privacy-note"' in client.get("/signup").get_data(as_text=True)
