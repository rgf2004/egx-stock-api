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
    keys.auth_fail_limiter.clear()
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


def test_resignup_with_existing_email_is_refused(client):
    assert signup(client).status_code == 200
    r = signup(client)
    assert r.status_code == 400
    assert len(all_keys()) == 1  # nothing created, nothing revoked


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


# ---- sign in / account --------------------------------------------------

import re  # noqa: E402


def extract_key(response):
    html = response.get_data(as_text=True)
    return next(w for w in html.replace("<", " ").replace(">", " ").split() if w.startswith("egx_"))


def post(client, path, ip="1.2.3.4", **data):
    return client.post(path, data=data, headers={"CF-Connecting-IP": ip})


def csrf(client):
    html = client.get("/account").get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def key_row(raw):
    return next(k for k in all_keys() if k.key_hash == keys.hash_key(raw))


@pytest.fixture
def key1(client):
    return extract_key(signup(client))


@pytest.fixture
def anon(client):
    """A fresh browser (no cookies) for the same app and database."""
    return appmod.app.test_client()


def test_signin_page_loads(anon, client):
    r = anon.get("/signin")
    assert r.status_code == 200 and 'name="key"' in r.get_data(as_text=True)


def test_signup_signs_the_user_in(client, key1):
    r = client.get("/account")
    assert r.status_code == 200 and key1[:8] in r.get_data(as_text=True)


def test_account_requires_signin(anon, client):
    r = anon.get("/account")
    assert r.status_code == 302 and "/signin" in r.headers["Location"]


def test_signin_with_key_then_account(anon, key1):
    r = post(anon, "/signin", key=key1)
    assert r.status_code == 302 and r.headers["Location"].endswith("/account")
    page = anon.get("/account")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert key1[:8] in html and "المستخدم الآن" in html
    assert key1 not in html  # raw key never rendered back
    assert page.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("bad", ["", "egx_nope", "x" * 40])
def test_signin_rejects_bad_key(anon, key1, bad):
    assert post(anon, "/signin", key=bad).status_code == 401
    assert anon.get("/account").status_code == 302


def test_signout(client, key1):
    assert post(client, "/signout", csrf=csrf(client)).status_code == 302
    assert client.get("/account").status_code == 302


def test_post_actions_need_csrf(client, key1):
    assert post(client, "/signout").status_code == 400
    assert post(client, "/account/keys").status_code == 400
    assert post(client, "/account/keys", csrf="wrong").status_code == 400
    row = key_row(key1)
    assert post(client, f"/account/keys/{row.id}/revoke", csrf="wrong").status_code == 400
    assert len(all_keys()) == 1 and all_keys()[0].revoked_at is None


def test_create_additional_keys_up_to_cap(client, key1):
    created = [key1]
    for _ in range(keys.MAX_ACTIVE_KEYS_PER_EMAIL - 1):
        r = post(client, "/account/keys", csrf=csrf(client))
        assert r.status_code == 200
        assert r.headers["Cache-Control"] == "no-store"
        created.append(extract_key(r))
    assert len(set(created)) == keys.MAX_ACTIVE_KEYS_PER_EMAIL
    assert post(client, "/account/keys", csrf=csrf(client)).status_code == 400
    assert len(all_keys()) == keys.MAX_ACTIVE_KEYS_PER_EMAIL
    for k in created:  # each new key can sign in
        assert post(appmod.app.test_client(), "/signin", key=k).status_code == 302


def test_lost_key_can_be_revoked_after_signing_in_with_another(anon, client, key1):
    key2 = extract_key(post(client, "/account/keys", csrf=csrf(client)))
    lost = key_row(key1)
    post(anon, "/signin", key=key2)
    r = post(anon, f"/account/keys/{lost.id}/revoke", csrf=csrf(anon))
    assert r.status_code == 302
    assert "ملغى" in anon.get("/account").get_data(as_text=True)
    assert post(appmod.app.test_client(), "/signin", key=key1).status_code == 401  # dead
    assert post(appmod.app.test_client(), "/signin", key=key2).status_code == 302


def test_revoked_key_session_is_ended(anon, client, key1):
    # `client` is signed in with key1; revoke key1 from another browser
    key2 = extract_key(post(client, "/account/keys", csrf=csrf(client)))
    post(anon, "/signin", key=key2)
    post(anon, f"/account/keys/{key_row(key1).id}/revoke", csrf=csrf(anon))
    assert client.get("/account").status_code == 302  # old session no longer valid


def test_revoking_own_key_signs_out(client, key1):
    post(client, "/account/keys", csrf=csrf(client))
    r = post(client, f"/account/keys/{key_row(key1).id}/revoke", csrf=csrf(client))
    assert r.status_code == 302 and "/signin" in r.headers["Location"]
    assert client.get("/account").status_code == 302


def test_revoking_frees_a_slot(client, key1):
    for _ in range(keys.MAX_ACTIVE_KEYS_PER_EMAIL - 1):
        post(client, "/account/keys", csrf=csrf(client))
    assert post(client, "/account/keys", csrf=csrf(client)).status_code == 400
    victim = next(k for k in all_keys() if k.key_hash != keys.hash_key(key1))
    assert post(client, f"/account/keys/{victim.id}/revoke", csrf=csrf(client)).status_code == 302
    assert post(client, "/account/keys", csrf=csrf(client)).status_code == 200


def test_last_active_key_cannot_be_revoked(client, key1):
    r = post(client, f"/account/keys/{key_row(key1).id}/revoke", csrf=csrf(client))
    assert r.status_code == 400
    assert client.get("/account").status_code == 200


def test_cannot_revoke_another_users_key(client, key1):
    other_client = appmod.app.test_client()
    other = extract_key(signup(other_client, "other@example.com", ip="5.5.5.5"))
    r = post(client, f"/account/keys/{key_row(other).id}/revoke", csrf=csrf(client))
    assert r.status_code == 404
    assert key_row(other).revoked_at is None
    assert other[:8] not in client.get("/account").get_data(as_text=True)


def test_wrong_key_attempts_are_rate_limited(anon, client):
    for _ in range(20):
        assert post(anon, "/signin", key="egx_wrong").status_code == 401
    assert post(anon, "/signin", key="egx_wrong").status_code == 429


def test_signin_and_account_disabled_without_database(monkeypatch):
    db.reset_db()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    c = appmod.app.test_client()
    assert c.get("/signin").status_code == 200
    assert 'name="key"' not in c.get("/signin").get_data(as_text=True)
    assert post(c, "/signin", key="egx_x").status_code == 503
    assert c.get("/account").status_code in (302, 503)


def test_home_links_only_when_database_configured(client, monkeypatch):
    html = client.get("/").get_data(as_text=True)
    assert 'href="/signin"' in html and 'href="/signup"' in html
    db.reset_db()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    html = appmod.app.test_client().get("/").get_data(as_text=True)
    assert 'href="/signin"' not in html and 'href="/signup"' not in html


def test_home_shows_account_links_when_signed_in(client, key1):
    html = client.get("/").get_data(as_text=True)
    assert 'href="/account"' in html and "تسجيل الخروج" in html
    assert 'href="/signin"' not in html
