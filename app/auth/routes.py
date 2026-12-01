from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app import db
from app.auth import bp
from app.auth.forms import LoginForm, SignupForm
from app.models import FailedLogin, Role, User


def _safe_next(target):
    """Only allow redirects back to a path on this site."""
    if not target:
        return None
    # Browsers read "\" as "/" and ignore tabs and newlines, so "/\evil.com"
    # becomes "//evil.com" (another site) even though it starts with one "/".
    if "\\" in target or any(ord(c) < 32 for c in target):
        return None
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc or not target.startswith("/") or target.startswith("//"):
        return None
    return target


# ---------- Login lockout ----------

def _lockout_key(username):
    return username.strip().lower()[:30]


def _window_start():
    """Failures before this time no longer count toward a lockout."""
    window = timedelta(minutes=current_app.config["LOGIN_LOCKOUT_MINUTES"])
    return datetime.now(timezone.utc).replace(tzinfo=None) - window


def _is_locked_out(username):
    failures = FailedLogin.query.filter(
        FailedLogin.username_lower == _lockout_key(username), FailedLogin.created_at >= _window_start()
    ).count()
    return failures >= current_app.config["LOGIN_MAX_FAILURES"]


def _record_failure(username):
    # Rows older than the window can never count again, so drop them (for every
    # username) before adding this one. Otherwise guesses at made-up usernames,
    # which never log in successfully, would stay in the table forever.
    FailedLogin.query.filter(FailedLogin.created_at < _window_start()).delete()
    db.session.add(FailedLogin(username_lower=_lockout_key(username)))
    db.session.commit()


def _clear_failures(username):
    FailedLogin.query.filter_by(username_lower=_lockout_key(username)).delete()
    db.session.commit()


def _redirect_after_login():
    if not current_user.has_role:
        return redirect(url_for("auth.choose_role"))
    return redirect(url_for("main.home"))


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user.is_authenticated:
        return _redirect_after_login()

    form = SignupForm()
    if form.validate_on_submit():
        user = User(
            username=form.username.data,
            display_name=form.display_name.data,
            password=form.password.data,
        )
        db.session.add(user)
        db.session.commit()
        login_user(user)
        return redirect(url_for("auth.choose_role"))

    return render_template("auth/signup.html", form=form)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return _redirect_after_login()

    form = LoginForm()
    if form.validate_on_submit():
        username = form.username.data
        if _is_locked_out(username):
            # Checked before the password, so guesses during a lockout tell nothing.
            minutes = current_app.config["LOGIN_LOCKOUT_MINUTES"]
            flash(f"Too many failed attempts. Try again in {minutes} minutes.", "error")
            return render_template("auth/login.html", form=form), 429
        user = User.find_by_username(username)
        if user is None or not user.check_password(form.password.data):
            _record_failure(username)
            flash("Incorrect username or password.", "error")
        else:
            _clear_failures(username)
            login_user(user)
            if not user.has_role:
                return redirect(url_for("auth.choose_role"))
            return redirect(_safe_next(request.args.get("next")) or url_for("main.home"))

    return render_template("auth/login.html", form=form)


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You've been logged out.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/choose-role", methods=["GET", "POST"])
@login_required
def choose_role():
    # The choice is made once; afterwards this page just sends you on.
    if current_user.has_role:
        return redirect(url_for("main.home"))

    error = None
    if request.method == "POST":
        role = request.form.get("role")
        if role in Role.SELECTABLE:
            current_user.role = role
            db.session.commit()
            flash(f"Welcome! You're all set up as a {role}.", "success")
            return redirect(url_for("main.home"))
        error = "Please choose Buyer or Seller to continue."

    return render_template("auth/choose_role.html", error=error)
