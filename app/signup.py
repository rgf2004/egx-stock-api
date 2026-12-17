"""Sign up / sign in / account pages (email + password) and API key management."""
import hmac
import secrets

from flask import (
    Blueprint, abort, flash, make_response, redirect, render_template, request,
    session, url_for,
)

import db
from keys import (
    AccountError, create_account, create_additional_key, get_user, list_keys,
    login, revoke_key, usage_summary,
)

bp = Blueprint("signup", __name__)

ERRORS = {
    "invalid_email": ("البريد الإلكتروني غير صالح.", 400),
    "weak_password": ("كلمة المرور يجب أن تكون 8 أحرف على الأقل (وبحد أقصى 128) ولا تساوي بريدك الإلكتروني.", 400),
    "password_mismatch": ("كلمتا المرور غير متطابقتين.", 400),
    "email_exists": ("هذا البريد مسجل بالفعل. سجّل الدخول بدلاً من ذلك.", 400),
    "invalid_credentials": ("البريد الإلكتروني أو كلمة المرور غير صحيحة.", 401),
    "too_many_keys": ("وصلت للحد الأقصى من المفاتيح النشطة. ألغِ مفتاحاً قبل إنشاء مفتاح جديد.", 400),
    "not_found": ("المفتاح غير موجود.", 404),
    "rate_limited": ("محاولات كثيرة. حاول مرة أخرى بعد قليل.", 429),
    "unavailable": ("خدمة الحسابات غير متاحة حالياً. الخدمة المجانية بدون مفتاح تعمل كالمعتاد.", 503),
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
        "signed_in": bool(session.get("user_id")),
        # Links to these pages only appear when a database is configured.
        "signup_enabled": db._configured(),
    }


def _page(template, status=200, **ctx):
    response = make_response(render_template(template, **ctx), status)
    response.headers["Cache-Control"] = "no-store"
    return response


def _sign_in(user):
    session.clear()  # fresh session on login (no fixation)
    session.permanent = True
    session["user_id"] = user.id


def _unavailable(template):
    text, status = ERRORS["unavailable"]
    return _page(template, status, enabled=False, error=text)


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "GET":
        return _page("signup.html", enabled=db.ensure_ready())

    # Honeypot: real users never fill this hidden field.
    if request.form.get("website"):
        return _page("signup.html", 400, enabled=True, error=ERRORS["invalid_email"][0])
    if not db.ensure_ready():
        return _unavailable("signup.html")
    try:
        with db.session_scope() as dbs:
            user, key, _row = create_account(
                dbs, request.form.get("email"), request.form.get("password"),
                request.form.get("confirm"), client_ip(),
            )
    except AccountError as e:
        text, status = ERRORS[e.code]
        return _page("signup.html", status, enabled=True, error=text,
                     email=(request.form.get("email") or "").strip())
    except Exception:
        return _unavailable("signup.html")
    _sign_in(user)
    return _page("key_created.html", key=key)


@bp.route("/signin", methods=["GET", "POST"])
def signin():
    if request.method == "GET":
        return _page("signin.html", enabled=db.ensure_ready())
    if not db.ensure_ready():
        return _unavailable("signin.html")
    try:
        with db.session_scope() as dbs:
            user = login(dbs, request.form.get("email"), request.form.get("password"), client_ip())
    except AccountError as e:
        text, status = ERRORS[e.code]
        return _page("signin.html", status, enabled=True, error=text,
                     email=(request.form.get("email") or "").strip())
    except Exception:
        return _unavailable("signin.html")
    _sign_in(user)
    return redirect(url_for("signup.account"))


@bp.route("/signout", methods=["POST"])
def signout():
    check_csrf()
    session.clear()
    return redirect(url_for("home"))


def _with_account(action):
    """Run action(dbs, user) for the signed-in user, or send to /signin."""
    if not db.ensure_ready():
        return _unavailable("signin.html")
    try:
        with db.session_scope() as dbs:
            user = get_user(dbs, session.get("user_id"))
            if user is None:
                session.clear()
                return redirect(url_for("signup.signin"))
            return action(dbs, user)
    except Exception:
        return _unavailable("signin.html")


def _account_page(dbs, user, status=200, error=None):
    from access import usage as usage_counter  # imported here: access imports this module
    usage_counter.flush()  # save pending in-memory counts so the page is current
    key_rows = list_keys(dbs, user)
    return _page("account.html", status, keys=key_rows, usage=usage_summary(dbs, key_rows),
                 email=user.email, error=error)


@bp.route("/account")
def account():
    return _with_account(lambda dbs, user: _account_page(dbs, user))


@bp.route("/account/keys", methods=["POST"])
def create_key():
    check_csrf()

    def action(dbs, user):
        try:
            key, _row = create_additional_key(dbs, user)
        except AccountError as e:
            text, status = ERRORS[e.code]
            return _account_page(dbs, user, status, text)
        return _page("key_created.html", key=key)

    return _with_account(action)


@bp.route("/account/keys/<int:key_id>/revoke", methods=["POST"])
def revoke(key_id):
    check_csrf()

    def action(dbs, user):
        try:
            revoke_key(dbs, user, key_id)
        except AccountError as e:
            text, status = ERRORS[e.code]
            return _account_page(dbs, user, status, text)
        from access import key_cache  # imported here: access imports this module
        key_cache.clear()  # a revoked key stops working immediately
        flash("تم إلغاء المفتاح.")
        return redirect(url_for("signup.account"))

    return _with_account(action)
