"""Signup pages: email -> API key (shown once). Email verification comes later."""
from flask import Blueprint, make_response, render_template, request

import db
from keys import SignupError, create_key_for_email

bp = Blueprint("signup", __name__)

ERRORS = {
    "invalid_email": ("البريد الإلكتروني غير صالح.", 400),
    "too_many_keys": ("تعذر إصدار مفتاح جديد لهذا البريد. حاول لاحقاً.", 400),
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
