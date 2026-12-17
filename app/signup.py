"""Sign up / sign in / account pages for API keys.

There are no passwords and emails are not verified yet, so "signing in" means
proving possession of an active API key. The session cookie only stores the id
of that key and is re-checked on every request.
"""
import hmac
import secrets

from flask import (
    Blueprint, abort, flash, make_response, redirect, render_template, request,
    session, url_for,
)

import db
from keys import (
    SignupError, active_key_by_id, authenticate, create_additional_key,
    create_key_for_email, list_keys, revoke_key,
)

bp = Blueprint("signup", __name__)

ERRORS = {
    "invalid_email": ("البريد الإلكتروني غير صالح.", 400),
    "email_exists": ("هذا البريد مسجل بالفعل. إذا كان لديك مفتاح فسجّل الدخول به.", 400),
    "too_many_keys": ("وصلت للحد الأقصى من المفاتيح النشطة. ألغِ مفتاحاً قبل إنشاء مفتاح جديد.", 400),
    "invalid_key": ("المفتاح غير صحيح أو ملغى.", 401),
    "last_key": ("لا يمكن إلغاء آخر مفتاح نشط. أنشئ مفتاحاً جديداً أولاً ثم ألغِ القديم.", 400),
    "not_found": ("المفتاح غير موجود.", 404),
    "rate_limited": ("محاولات كثيرة. حاول مرة أخرى بعد قليل.", 429),
    "unavailable": ("خدمة المفاتيح غير متاحة حالياً. الخدمة المجانية بدون مفتاح تعمل كالمعتاد.", 503),
}


def client_ip():
    # Behind the Cloudflare Tunnel the real client is in CF-Connecting-IP.
    return request.headers.get("CF-Connecting-IP") or request.remote_addr or "unknown"


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def check_csrf():
    sent = request.form.get("csrf", "")
    if not hmac.compare_digest(sent, session.get("csrf", "")):
        abort(400)


@bp.app_context_processor
def inject_globals():
    return {
        "csrf_token": csrf_token,
        "signed_in": bool(session.get("key_id")),
        # Links to these pages only appear when a database is configured.
        "signup_enabled": bool(db._configured()),
    }


def _page(template, status=200, **ctx):
    response = make_response(render_template(template, **ctx), status)
    response.headers["Cache-Control"] = "no-store"
    return response


def _sign_in(row):
    session.clear()
    session.permanent = True
    session["key_id"] = row.id


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "GET":
        return _page("signup.html", enabled=db.ensure_ready())

    # Honeypot: real users never fill this hidden field.
    if request.form.get("website"):
        return _page("signup.html", 400, enabled=True, error=ERRORS["invalid_email"][0])
    if not db.ensure_ready():
        text, status = ERRORS["unavailable"]
        return _page("signup.html", status, enabled=False, error=text)
    try:
        with db.session_scope() as dbs:
            key, row = create_key_for_email(dbs, request.form.get("email"), client_ip())
    except SignupError as e:
        text, status = ERRORS[e.code]
        return _page("signup.html", status, enabled=True, error=text)
    except Exception:
        text, status = ERRORS["unavailable"]
        return _page("signup.html", status, enabled=False, error=text)
    _sign_in(row)
    return _page("key_created.html", key=key)


@bp.route("/signin", methods=["GET", "POST"])
def signin():
    if request.method == "GET":
        return _page("signin.html", enabled=db.ensure_ready())
    if not db.ensure_ready():
        text, status = ERRORS["unavailable"]
        return _page("signin.html", status, enabled=False, error=text)
    try:
        with db.session_scope() as dbs:
            row = authenticate(dbs, request.form.get("key"), client_ip())
    except SignupError as e:
        text, status = ERRORS[e.code]
        return _page("signin.html", status, enabled=True, error=text)
    except Exception:
        text, status = ERRORS["unavailable"]
        return _page("signin.html", status, enabled=False, error=text)
    _sign_in(row)
    return redirect(url_for("signup.account"))


@bp.route("/signout", methods=["POST"])
def signout():
    check_csrf()
    session.clear()
    return redirect(url_for("home"))


def _with_account(action):
    """Run action(dbs, current_key) for the signed-in user, or send to /signin."""
    if not db.ensure_ready():
        text, status = ERRORS["unavailable"]
        return _page("signin.html", status, enabled=False, error=text)
    try:
        with db.session_scope() as dbs:
            current = active_key_by_id(dbs, session.get("key_id"))
            if current is None:
                session.clear()
                return redirect(url_for("signup.signin"))
            return action(dbs, current)
    except Exception:
        text, status = ERRORS["unavailable"]
        return _page("signin.html", status, enabled=False, error=text)


@bp.route("/account")
def account():
    def action(dbs, current):
        return _page("account.html", keys=list_keys(dbs, current), current_id=current.id)

    return _with_account(action)


@bp.route("/account/keys", methods=["POST"])
def create_key():
    check_csrf()

    def action(dbs, current):
        try:
            key, _row = create_additional_key(dbs, current)
        except SignupError as e:
            text, status = ERRORS[e.code]
            return _page("account.html", status, keys=list_keys(dbs, current),
                         current_id=current.id, error=text)
        return _page("key_created.html", key=key)

    return _with_account(action)


@bp.route("/account/keys/<int:key_id>/revoke", methods=["POST"])
def revoke(key_id):
    check_csrf()

    def action(dbs, current):
        try:
            revoke_key(dbs, current, key_id)
        except SignupError as e:
            text, status = ERRORS[e.code]
            return _page("account.html", status, keys=list_keys(dbs, current),
                         current_id=current.id, error=text)
        if key_id == current.id:
            session.clear()  # the key that signed us in is gone
            return redirect(url_for("signup.signin"))
        flash("تم إلغاء المفتاح.")
        return redirect(url_for("signup.account"))

    return _with_account(action)
