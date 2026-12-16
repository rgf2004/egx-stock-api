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


# ---- key management -------------------------------------------------------

def extract_key(response):
    html = response.get_data(as_text=True)
    return next(w for w in html.replace("<", " ").replace(">", " ").split() if w.startswith("egx_"))


def post(client, path, ip="1.2.3.4", **data):
    return client.post(path, data=data, headers={"CF-Connecting-IP": ip})


@pytest.fixture
def key1(client):
    return extract_key(signup(client))


def test_manage_login_page(client):
    r = client.get("/keys")
    assert r.status_code == 200 and 'name="key"' in r.get_data(as_text=True)


def test_manage_lists_own_keys_and_marks_current(client, key1):
    r = post(client, "/keys", key=key1)
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and key1[:8] in html and "المستخدم الآن" in html
    assert key1 not in html.replace('value="' + key1 + '"', "")  # raw key only in hidden fields
    assert r.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("bad", ["", "egx_nope", "x" * 40])
def test_manage_rejects_bad_key(client, key1, bad):
    assert post(client, "/keys", key=bad).status_code == 401


def test_create_additional_keys_up_to_cap(client, key1):
    created = [key1]
    for _ in range(keys.MAX_ACTIVE_KEYS_PER_EMAIL - 1):
        r = post(client, "/keys/create", key=key1)
        assert r.status_code == 200
        created.append(extract_key(r))
    assert len(set(created)) == keys.MAX_ACTIVE_KEYS_PER_EMAIL
    r = post(client, "/keys/create", key=key1)
    assert r.status_code == 400
    assert len(all_keys()) == keys.MAX_ACTIVE_KEYS_PER_EMAIL
    # every new key can open the management screen
    assert all(post(client, "/keys", key=k).status_code == 200 for k in created)


def test_lost_key_can_be_revoked_with_another_key(client, key1):
    key2 = extract_key(post(client, "/keys/create", key=key1))
    lost = next(k for k in all_keys() if k.key_hash == keys.hash_key(key1))
    r = post(client, "/keys/revoke", key=key2, key_id=lost.id)
    assert r.status_code == 200 and "تم إلغاء المفتاح" in r.get_data(as_text=True)
    assert post(client, "/keys", key=key1).status_code == 401  # revoked key is dead
    assert post(client, "/keys", key=key2).status_code == 200


def test_revoking_frees_a_slot(client, key1):
    for _ in range(keys.MAX_ACTIVE_KEYS_PER_EMAIL - 1):
        post(client, "/keys/create", key=key1)
    assert post(client, "/keys/create", key=key1).status_code == 400
    victim = [k for k in all_keys() if k.key_hash != keys.hash_key(key1)][0]
    assert post(client, "/keys/revoke", key=key1, key_id=victim.id).status_code == 200
    assert post(client, "/keys/create", key=key1).status_code == 200


def test_last_active_key_cannot_be_revoked(client, key1):
    only = all_keys()[0]
    r = post(client, "/keys/revoke", key=key1, key_id=only.id)
    assert r.status_code == 400
    assert post(client, "/keys", key=key1).status_code == 200


def test_cannot_revoke_or_see_another_users_keys(client, key1):
    other = extract_key(signup(client, "other@example.com", ip="5.5.5.5"))
    others_row = next(k for k in all_keys() if k.key_hash == keys.hash_key(other))
    r = post(client, "/keys/revoke", key=key1, key_id=others_row.id)
    assert r.status_code == 404
    assert post(client, "/keys", key=other).status_code == 200  # still active
    assert other[:8] not in post(client, "/keys", key=key1).get_data(as_text=True)


def test_revoke_bad_id_is_handled(client, key1):
    assert post(client, "/keys/revoke", key=key1, key_id="abc").status_code == 404
    assert post(client, "/keys/revoke", key=key1, key_id="99999").status_code == 404


def test_wrong_key_attempts_are_rate_limited(client):
    for _ in range(20):
        assert post(client, "/keys", key="egx_wrong").status_code == 401
    assert post(client, "/keys", key="egx_wrong").status_code == 429


def test_management_disabled_without_database(monkeypatch):
    db.reset_db()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    c = appmod.app.test_client()
    assert c.get("/keys").status_code == 200
    assert post(c, "/keys", key="egx_x").status_code == 503
