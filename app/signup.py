"""Signup pages: email -> API key (shown once). Email verification comes later."""
from flask import Blueprint, make_response, render_template, request

import db
from keys import (
    SignupError, authenticate, create_additional_key, create_key_for_email,
    list_keys, revoke_key,
)

bp = Blueprint("signup", __name__)

ERRORS = {
    "invalid_email": ("البريد الإلكتروني غير صالح.", 400),
    "email_exists": ("هذا البريد مسجل بالفعل. إذا كان لديك مفتاح يمكنك إدارة مفاتيحك من صفحة إدارة المفاتيح.", 400),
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


def _page(template, status=200, **ctx):
    return render_template(template, **ctx), status


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "GET":
        return _page("signup.html", enabled=db.ensure_ready())

    # Honeypot: real users never fill this hidden field.
    if request.form.get("website"):
        return _page("signup.html", status=400, enabled=True, error=ERRORS["invalid_email"][0])

    if not db.ensure_ready():
        text, status = ERRORS["unavailable"]
        return _page("signup.html", status=status, enabled=False, error=text)

    try:
        with db.session_scope() as session:
            key = create_key_for_email(session, request.form.get("email"), client_ip())
    except SignupError as e:
        text, status = ERRORS[e.code]
        return _page("signup.html", status=status, enabled=True, error=text)
    except Exception:
        text, status = ERRORS["unavailable"]
        return _page("signup.html", status=status, enabled=False, error=text)

    response = make_response(render_template("key_created.html", key=key))
    response.headers["Cache-Control"] = "no-store"  # the key is shown only once
    return response


def _manage_page(session, auth_key, raw_key, status=200, error=None, notice=None):
    response = make_response(
        render_template(
            "manage_keys.html",
            enabled=True,
            keys=list_keys(session, auth_key),
            auth_key_id=auth_key.id,
            raw_key=raw_key,
            error=error,
            notice=notice,
        ),
        status,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _login_page(error=None, status=200, enabled=True):
    return _page("manage_login.html", status=status, enabled=enabled, error=error)


@bp.route("/keys", methods=["GET", "POST"])
def manage_keys():
    """List, create and revoke keys. Authenticated by an existing active key."""
    if request.method == "GET":
        return _login_page(enabled=db.ensure_ready())
    return _with_key(lambda session, auth: _manage_page(session, auth, request.form["key"].strip()))


@bp.route("/keys/create", methods=["POST"])
def create_key():
    def action(session, auth):
        try:
            new_key = create_additional_key(session, auth)
        except SignupError as e:
            text, status = ERRORS[e.code]
            return _manage_page(session, auth, request.form["key"].strip(), status, error=text)
        response = make_response(render_template("key_created.html", key=new_key))
        response.headers["Cache-Control"] = "no-store"
        return response

    return _with_key(action)


@bp.route("/keys/revoke", methods=["POST"])
def revoke():
    def action(session, auth):
        raw = request.form["key"].strip()
        try:
            revoke_key(session, auth, int(request.form.get("key_id", "")))
        except (ValueError, SignupError) as e:
            code = e.code if isinstance(e, SignupError) else "not_found"
            text, status = ERRORS[code]
            return _manage_page(session, auth, raw, status, error=text)
        return _manage_page(session, auth, raw, notice="تم إلغاء المفتاح.")

    return _with_key(action)


def _with_key(action):
    if not db.ensure_ready():
        text, status = ERRORS["unavailable"]
        return _login_page(text, status, enabled=False)
    try:
        with db.session_scope() as session:
            try:
                auth = authenticate(session, request.form.get("key"), client_ip())
            except SignupError as e:
                text, status = ERRORS[e.code]
                return _login_page(text, status)
            return action(session, auth)
    except Exception:
        text, status = ERRORS["unavailable"]
        return _login_page(text, status, enabled=False)
